"""測試：python -m pytest

需要 ffmpeg 的測試會自己產生幾支模擬 iPhone 的小影片（HDR、直拍、有 GPS 資訊…），
沒有 ffmpeg 時會自動略過。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from iphone_converter import cli
from iphone_converter.core import (
    ConversionCancelled,
    ConverterError,
    ConvertOptions,
    Job,
    MediaInfo,
    Tools,
    _make_progress,
    _parse_time,
    assign_outputs,
    build_plan,
    convert,
    expand_inputs,
    find_tools,
    format_duration,
    format_size,
    probe,
    target_size,
)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="需要 ffmpeg")


# ---------------------------------------------------------------- 小工具

def make_info(**kw) -> MediaInfo:
    base = dict(
        path=Path("IMG_0001.MOV"), duration=10.0, video_index=0, video_codec="hevc",
        width=1920, height=1080, pix_fmt="yuv420p", bit_depth=8, fps=30.0,
        audio_index=1, audio_codec="aac", audio_channels=2,
    )
    base.update(kw)
    return MediaInfo(**base)


def fake_tools(**kw) -> Tools:
    base = dict(ffmpeg="ffmpeg", ffprobe="ffprobe", version="6.1", has_zscale=True,
                has_tonemap=True, has_colorspace=True)
    base.update(kw)
    return Tools(**base)


def ffprobe_json(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    return json.loads(out)


def mean_luma(path: Path) -> float:
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-vf",
         "signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"],
        capture_output=True, text=True,
    ).stderr
    values = [float(line.rsplit("=", 1)[1]) for line in out.splitlines() if "YAVG=" in line]
    return sum(values) / len(values)


def video_hash(path: Path) -> str:
    return subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v",
         "-c", "copy", "-f", "streamhash", "-hash", "md5", "-"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


# ---------------------------------------------------------------- 測試素材

@pytest.fixture(scope="session")
def media(tmp_path_factory):
    if not HAS_FFMPEG:
        pytest.skip("需要 ffmpeg")
    d = tmp_path_factory.mktemp("media")
    src = "testsrc2=size=320x180:rate=30:duration=2"

    # SDR 參考畫面，以及用 BT.2408 方式（SDR 白 = 203 nits）做成的 HLG 版本
    ff("-f", "lavfi", "-i", src, "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "10", str(d / "ref.mp4"))
    hlg_filter = (
        "zscale=tin=bt709:min=bt709:pin=bt709:rin=tv:t=linear:p=bt709:npl=203,format=gbrpf32le,"
        "zscale=p=bt2020,zscale=t=arib-std-b67:m=bt2020nc:r=tv:npl=203,format=yuv420p10le"
    )
    x265_hlg = "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:log-level=error"
    ff("-i", str(d / "ref.mp4"), "-f", "lavfi", "-i", "sine=f=440:d=2",
       "-vf", hlg_filter, "-c:v", "libx265", "-x265-params", x265_hlg, "-tag:v", "hvc1",
       "-c:a", "aac", "-shortest", "-f", "mov", str(d / "hlg_plain.mov"))
    # 模擬 iPhone 直拍：加上旋轉資訊、拍攝時間與 GPS
    ff("-display_rotation", "90", "-i", str(d / "hlg_plain.mov"), "-c", "copy",
       "-metadata", "creation_time=2024-05-01T04:34:56Z",
       "-metadata", "com.apple.quicktime.creationdate=2024-05-01T12:34:56+0800",
       "-metadata", "com.apple.quicktime.location.ISO6709=+25.0330+121.5654+010.000/",
       "-metadata", "com.apple.quicktime.model=iPhone 15 Pro",
       "-movflags", "use_metadata_tags", "-f", "mov", str(d / "IMG_HDR.MOV"))
    ff("-f", "lavfi", "-i", src, "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx265",
       "-x265-params", "log-level=error", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le",
       "-shortest", "-f", "mov", str(d / "IMG_PCM.MOV"))
    ff("-f", "lavfi", "-i", src, "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264",
       "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "-f", "mov", str(d / "IMG_H264.MOV"))
    ff("-f", "lavfi", "-i", src, "-c:v", "libx265", "-x265-params", "log-level=error",
       "-pix_fmt", "yuv420p", "-f", "mov", str(d / "IMG_SILENT.MOV"))
    (d / "BROKEN.MOV").write_bytes(b"this is not a video" * 100)
    return d


@pytest.fixture(scope="session")
def tools():
    if not HAS_FFMPEG:
        pytest.skip("需要 ffmpeg")
    return find_tools()


# ---------------------------------------------------------------- 單元測試（不需要 ffmpeg）

def test_parse_time_formats():
    utc = datetime(2024, 5, 1, 4, 34, 56, tzinfo=timezone.utc)
    assert _parse_time("2024-05-01T04:34:56.000000Z") == utc
    assert _parse_time("2024-05-01T12:34:56+0800") == utc
    assert _parse_time("2024-05-01T12:34:56+08:00") == utc
    assert _parse_time("2024-05-01 04:34:56") == utc
    assert _parse_time("1904-01-01T00:00:00Z") is None
    assert _parse_time("garbage") is None
    assert _parse_time(None) is None


def test_target_size():
    landscape = make_info(width=3840, height=2160)
    assert target_size(landscape, 1080) == (1920, 1080)
    assert target_size(landscape, None) is None
    assert target_size(landscape, 2160) is None          # 不放大
    portrait = make_info(width=3840, height=2160, rotation=-90)
    assert portrait.display_size == (2160, 3840)
    assert target_size(portrait, 720) == (720, 1280)
    odd = make_info(width=1920, height=1440)              # 4:3
    assert target_size(odd, 720) == (960, 720)


def test_build_plan_hdr_uses_tonemap():
    info = make_info(pix_fmt="yuv420p10le", bit_depth=10, color_transfer="arib-std-b67",
                     color_primaries="bt2020", color_space="bt2020nc", dolby_vision=True)
    plan = build_plan(info, ConvertOptions(), "out.mp4", fake_tools())
    vf = plan.args[plan.args.index("-vf") + 1]
    assert "tin=arib-std-b67" in vf and "tonemap=tonemap=mobius" in vf
    assert vf.endswith("format=yuv420p")
    assert plan.args[plan.args.index("-color_trc") + 1] == "bt709"
    assert plan.args[plan.args.index("-c:v") + 1] == "libx264"
    assert not plan.copy_video
    assert any("Dolby Vision" in n for n in plan.notes)


def test_build_plan_hdr_fallback_without_zscale():
    info = make_info(pix_fmt="yuv420p10le", bit_depth=10, color_transfer="arib-std-b67")
    plan = build_plan(info, ConvertOptions(), "out.mp4", fake_tools(has_zscale=False))
    vf = plan.args[plan.args.index("-vf") + 1]
    assert vf.startswith("colorspace=") and "zscale" not in vf
    assert any("警告" in n for n in plan.notes)


def test_build_plan_copies_compatible_h264():
    plan = build_plan(make_info(video_codec="h264"), ConvertOptions(), "out.mp4", fake_tools())
    assert plan.copy_video
    assert plan.args[plan.args.index("-c:v") + 1] == "copy"
    assert plan.args[plan.args.index("-c:a") + 1] == "copy"
    # 要縮小解析度時就不能直接複製
    plan = build_plan(make_info(video_codec="h264"), ConvertOptions(max_resolution=720), "o.mp4", fake_tools())
    assert not plan.copy_video
    assert "scale=1280:720" in plan.args[plan.args.index("-vf") + 1]


def test_build_plan_remux_and_audio():
    info = make_info(audio_codec="pcm_s16le", dolby_vision=True)
    plan = build_plan(info, ConvertOptions(mode="remux"), "out.mp4", fake_tools())
    assert plan.args[plan.args.index("-c:v") + 1] == "copy"
    assert plan.args[plan.args.index("-tag:v") + 1] == "hvc1"
    assert "-strict" in plan.args
    assert plan.args[plan.args.index("-c:a") + 1] == "aac"
    silent = build_plan(make_info(audio_index=None, audio_codec=None), ConvertOptions(), "o.mp4", fake_tools())
    assert "-an" in silent.args


def test_build_plan_old_ffmpeg_uses_vsync():
    plan = build_plan(make_info(), ConvertOptions(), "out.mp4", fake_tools(version="4.4.2"))
    assert "-vsync" in plan.args and "-fps_mode" not in plan.args
    plan = build_plan(make_info(), ConvertOptions(), "out.mp4", fake_tools(version="N-118000-gabc"))
    assert "-fps_mode" in plan.args


def test_options_validation():
    with pytest.raises(ValueError):
        ConvertOptions(mode="avi")
    with pytest.raises(ValueError):
        ConvertOptions(crf=60)
    with pytest.raises(ValueError):
        ConvertOptions(preset="warp")


def test_expand_and_assign_outputs(tmp_path):
    phone = tmp_path / "phone"
    (phone / "trip").mkdir(parents=True)
    (phone / "converted").mkdir()
    for name in ("IMG_0001.MOV", "IMG_0001.mp4", "trip/IMG_0100.mov", "._IMG_0001.MOV",
                 "converted/IMG_0001.mp4", "notes.txt"):
        (phone / name).write_bytes(b"x")

    entries, warnings = expand_inputs([phone, phone / "IMG_0001.MOV", tmp_path / "missing.mov"])
    names = sorted(p.relative_to(phone).as_posix() for p, _ in entries)
    assert names == ["IMG_0001.MOV", "IMG_0001.mp4", "trip/IMG_0100.mov"]   # 不重複、略過 ._ 與 converted
    assert any("找不到" in w for w in warnings)

    # 預設：放在影片旁邊的 converted，同名衝突時自動加 _1
    outs = {j.source.name: j.output for j in assign_outputs(entries)}
    assert outs["IMG_0001.MOV"] == phone.resolve() / "converted" / "IMG_0001.mp4"
    assert outs["IMG_0001.mp4"] == phone.resolve() / "converted" / "IMG_0001_1.mp4"
    assert outs["IMG_0100.mov"] == phone.resolve() / "trip" / "converted" / "IMG_0100.mp4"

    # 指定輸出資料夾：保留子資料夾結構
    out = tmp_path / "out"
    outs = {j.source.name: j.output for j in assign_outputs(entries, out)}
    assert outs["IMG_0100.mov"] == out.resolve() / "trip" / "IMG_0100.mp4"

    # 輸出資料夾就是來源資料夾時，絕不覆蓋原始檔
    single, _ = expand_inputs([phone / "IMG_0001.mp4"])
    job = assign_outputs(single, phone)[0]
    assert job.output.name == "IMG_0001_1.mp4"


def test_progress_parsing():
    p = _make_progress({"out_time_us": "5000000", "speed": "2.5x", "progress": "continue"}, 10.0, 2.0)
    assert p.fraction == pytest.approx(0.5)
    assert p.speed == pytest.approx(2.5)
    assert p.eta == pytest.approx(2.0)
    p = _make_progress({"out_time_us": "N/A", "speed": "N/A", "progress": "continue"}, None, 1.0)
    assert p.fraction is None and p.speed is None and p.position == 0
    assert _make_progress({"progress": "end"}, 10.0, 3.0).fraction == 1.0


def test_formatting():
    assert format_duration(65) == "1:05"
    assert format_duration(3725) == "1:02:05"
    assert format_duration(None) == "--:--"
    assert format_size(512) == "512 B"
    assert format_size(1536 * 1024) == "1.5 MB"


# ---------------------------------------------------------------- 實際轉檔（需要 ffmpeg）

@needs_ffmpeg
def test_probe_iphone_like_file(media, tools):
    info = probe(media / "IMG_HDR.MOV", tools)
    assert info.video_codec == "hevc"
    assert info.is_hdr and info.hdr_label == "HLG"
    assert info.bit_depth == 10
    assert abs(info.rotation) == 90
    assert info.display_size == (180, 320)
    assert info.audio_codec == "aac"
    assert info.creation_time == datetime(2024, 5, 1, 4, 34, 56, tzinfo=timezone.utc)
    assert "HDR" in info.describe() and "直式" in info.describe()


@needs_ffmpeg
def test_convert_hdr_portrait_to_h264(media, tools, tmp_path):
    job = Job(media / "IMG_HDR.MOV", tmp_path / "IMG_HDR.mp4")
    result = convert(job, ConvertOptions(preset="ultrafast"), tools)
    assert result.status == "done"
    assert not list(tmp_path.glob("*.part"))

    data = ffprobe_json(job.output)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    a = next(s for s in data["streams"] if s["codec_type"] == "audio")
    assert v["codec_name"] == "h264" and v["codec_tag_string"] == "avc1"
    assert v["pix_fmt"] == "yuv420p"
    assert v.get("color_transfer") == "bt709" and v.get("color_primaries") == "bt709"
    assert (v["width"], v["height"]) == (180, 320)            # 已轉正
    assert not any("rotation" in sd for sd in v.get("side_data_list", []))
    assert a["codec_name"] == "aac"

    tags = data["format"]["tags"]
    assert tags["com.apple.quicktime.location.ISO6709"] == "+25.0330+121.5654+010.000/"
    assert tags["com.apple.quicktime.model"] == "iPhone 15 Pro"
    assert tags["creation_time"].startswith("2024-05-01T04:34:56")
    assert tags["major_brand"] == "isom"                       # 不是舊檔的 "qt"
    assert job.output.stat().st_mtime == pytest.approx(
        datetime(2024, 5, 1, 4, 34, 56, tzinfo=timezone.utc).timestamp())

    # 第二次執行：已存在就略過
    assert convert(job, ConvertOptions(), tools).status == "skipped"


@needs_ffmpeg
def test_hdr_colors_close_to_original(media, tools, tmp_path):
    """HDR → SDR 後的亮度應接近原本的 SDR 畫面（沒處理的話會明顯發灰 / 偏暗）。"""
    job = Job(media / "hlg_plain.mov", tmp_path / "hlg.mp4")
    convert(job, ConvertOptions(preset="ultrafast", crf=12), tools)
    reference = mean_luma(media / "ref.mp4")
    assert abs(mean_luma(job.output) - reference) < 10


@needs_ffmpeg
def test_remux_keeps_hevc_hdr_and_rotation(media, tools, tmp_path):
    job = Job(media / "IMG_HDR.MOV", tmp_path / "remux.mp4")
    convert(job, ConvertOptions(mode="remux"), tools)
    v = ffprobe_json(job.output)["streams"][0]
    assert v["codec_name"] == "hevc" and v["codec_tag_string"] == "hvc1"
    assert v.get("color_transfer") == "arib-std-b67"
    assert any(abs(sd.get("rotation", 0)) == 90 for sd in v.get("side_data_list", []))
    assert video_hash(job.output) == video_hash(media / "IMG_HDR.MOV")


@needs_ffmpeg
def test_h264_source_is_copied_losslessly(media, tools, tmp_path):
    job = Job(media / "IMG_H264.MOV", tmp_path / "h264.mp4")
    result = convert(job, ConvertOptions(), tools)
    assert any("直接複製" in n for n in result.notes)
    assert video_hash(job.output) == video_hash(media / "IMG_H264.MOV")


@needs_ffmpeg
def test_pcm_audio_silent_and_resize(media, tools, tmp_path):
    out = tmp_path / "pcm.mp4"
    convert(Job(media / "IMG_PCM.MOV", out), ConvertOptions(preset="ultrafast", max_resolution=90), tools)
    streams = ffprobe_json(out)["streams"]
    assert [s["codec_name"] for s in streams] == ["h264", "aac"]
    assert (streams[0]["width"], streams[0]["height"]) == (160, 90)

    out = tmp_path / "silent.mp4"
    convert(Job(media / "IMG_SILENT.MOV", out), ConvertOptions(preset="ultrafast"), tools)
    assert [s["codec_type"] for s in ffprobe_json(out)["streams"]] == ["video"]


@needs_ffmpeg
def test_cancel_removes_partial_file(media, tools, tmp_path):
    cancel = threading.Event()
    cancel.set()
    job = Job(media / "IMG_HDR.MOV", tmp_path / "cancel.mp4")
    with pytest.raises(ConversionCancelled):
        convert(job, ConvertOptions(), tools, cancel_event=cancel)
    assert list(tmp_path.iterdir()) == []


@needs_ffmpeg
def test_broken_file_raises(media, tools, tmp_path):
    with pytest.raises(ConverterError):
        convert(Job(media / "BROKEN.MOV", tmp_path / "broken.mp4"), ConvertOptions(), tools)
    assert list(tmp_path.iterdir()) == []


@needs_ffmpeg
def test_cli_batch(media, tmp_path, capsys):
    folder = tmp_path / "phone"
    folder.mkdir()
    for name in ("IMG_HDR.MOV", "IMG_H264.MOV", "BROKEN.MOV"):
        shutil.copy(media / name, folder / name)
    out = tmp_path / "out"

    assert cli.main([str(folder), "-o", str(out), "--dry-run"]) == 1   # 預演時就發現壞檔
    assert "無法讀取影片" in capsys.readouterr().out
    assert not out.exists()

    code = cli.main([str(folder), "-o", str(out), "--preset", "ultrafast"])
    text = capsys.readouterr().out
    assert code == 1                                  # BROKEN.MOV 失敗
    assert "成功 2、略過 0、失敗 1" in text
    assert sorted(p.name for p in out.iterdir()) == ["IMG_H264.mp4", "IMG_HDR.mp4"]

    os.remove(folder / "BROKEN.MOV")
    assert cli.main([str(folder), "-o", str(out)]) == 0
    assert "略過 2" in capsys.readouterr().out
