"""播放器測試：python -m pytest

需要真的播放的測試（自我檢查模式）只在找得到 libmpv、而且有螢幕可用時執行；
Linux 上可用 xvfb-run -a python -m pytest 在虛擬螢幕上跑。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("tkinter")  # 播放器需要 tkinter（部分 Linux / Homebrew Python 沒有內建）

from iphone_converter.player import describe_video, speed_label  # noqa: E402


def test_describe_video_iphone_hdr_portrait():
    params = {"w": 3840, "h": 2160, "dw": 3840, "dh": 2160, "gamma": "hlg", "rotate": 90}
    text = describe_video("hevc", params, 59.94, "d3d11va")
    assert text == "HEVC (H.265)，2160×3840，60fps，HDR (HLG)，直式，硬體解碼"


def test_describe_video_plain():
    params = {"w": 1920, "h": 1080, "gamma": "bt.1886", "rotate": 0}
    assert describe_video("h264", params, 30.0, "no") == "H.264，1920×1080，30fps，軟體解碼"
    assert describe_video("h264", None, 30.0, "no") == ""
    assert "HDR (PQ)" in describe_video("hevc", {"w": 1, "h": 1, "gamma": "pq"}, None, None)


def test_speed_label():
    assert [speed_label(s) for s in (0.25, 1.0, 1.5, 2.0)] == ["0.25x", "1x", "1.5x", "2x"]


def _mpv_available() -> bool:
    try:
        from iphone_converter.player import load_mpv_module

        load_mpv_module()
        return True
    except Exception:
        return False


def _display_available() -> bool:
    return os.name == "nt" or sys.platform == "darwin" or bool(os.environ.get("DISPLAY"))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg")
@pytest.mark.skipif(not _display_available(), reason="需要螢幕（Linux 可用 xvfb-run）")
@pytest.mark.skipif(not _mpv_available(), reason="需要 libmpv 與 python-mpv")
def test_player_plays_iphone_hdr_video(tmp_path):
    """實際開啟播放器、播放模擬的 iPhone 直拍 HDR 影片，檢查畫面真的有畫出來。"""
    video = tmp_path / "IMG_0001.MOV"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=6", "-f", "lavfi", "-i", "sine=d=6",
        "-vf", "format=yuv420p10le", "-c:v", "libx265", "-x265-params",
        "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:log-level=error",
        "-c:a", "aac", "-shortest", "-f", "mov", str(tmp_path / "landscape.mov"),
    ], check=True)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-display_rotation", "90",
                    "-i", str(tmp_path / "landscape.mov"), "-c", "copy", "-f", "mov", str(video)], check=True)

    report = tmp_path / "report.txt"
    env = dict(os.environ, IPHONE_CONVERTER_SMOKE_TEST=str(report))
    root = Path(__file__).resolve().parent.parent
    subprocess.run([sys.executable, "-m", "iphone_converter.player", str(video)],
                   env=env, cwd=str(root), timeout=120)
    text = report.read_text(encoding="utf-8")
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert values["player_ok"] == "True", text
    assert values["playing"] == "True", text
    assert values["gamma"] == "hlg"
    assert "直式" in values["info"] and "HDR (HLG)" in values["info"]
    assert float(values["brightness"]) > 10, f"畫面是黑的：{text}"
    assert values["fullscreen_toggle"] == "ok"
    assert values["converter_window"] == "ok"
