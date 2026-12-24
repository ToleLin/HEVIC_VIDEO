"""轉檔核心：找 ffmpeg、讀取影片資訊、組出 ffmpeg 指令、執行並回報進度。

這個模組不依賴任何圖形介面，命令列 (cli.py) 和視窗版 (gui.py) 共用它。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple, Union

PathLike = Union[str, "os.PathLike[str]"]

VIDEO_EXTENSIONS = (".mov", ".mp4", ".m4v")
OUTPUT_EXTENSION = ".mp4"
DEFAULT_OUTPUT_DIRNAME = "converted"

QUALITY_CRF = {"high": 18, "standard": 20, "small": 23}
SPEED_PRESETS = (
    "ultrafast", "superfast", "veryfast", "faster", "fast",
    "medium", "slow", "slower", "veryslow",
)
RESOLUTIONS = (2160, 1440, 1080, 720, 480)

# HDR 傳輸特性 → 顯示名稱。iPhone 12 之後預設錄的是 HLG (Dolby Vision 8.4)。
HDR_TRANSFERS = {"arib-std-b67": "HLG", "smpte2084": "PQ"}

# HDR → SDR 色調映射參數。用 SDR 參考畫面做過來回比對，
# mobius 在亮度與色彩上最接近原貌（hable 會整體偏暗）。
TONEMAP_ALGORITHM = "mobius"
TONEMAP_PARAM = 0.5

# 這些音訊格式直接複製進 MP4，其他的（例如 PCM）轉成 AAC。
COPYABLE_AUDIO = ("aac", "mp3")

# Windows 上從視窗程式呼叫 ffmpeg 時不要跳出黑色主控台視窗。
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


class ConverterError(Exception):
    """轉檔失敗（訊息可以直接顯示給使用者）。"""


class FFmpegNotFoundError(ConverterError):
    pass


class ConversionCancelled(ConverterError):
    pass


FFMPEG_INSTALL_HELP = """找不到 ffmpeg / ffprobe，請先安裝 ffmpeg：
  • Windows：在「命令提示字元」執行  winget install Gyan.FFmpeg
             或到 https://www.gyan.dev/ffmpeg/builds/ 下載，
             把 ffmpeg.exe 和 ffprobe.exe 放到本程式資料夾裡的 ffmpeg\\bin\\
  • macOS：  brew install ffmpeg
  • Linux：  sudo apt install ffmpeg
安裝後請重新開啟本程式。"""


# --------------------------------------------------------------------------
# 找 ffmpeg
# --------------------------------------------------------------------------

@dataclass
class Tools:
    ffmpeg: str
    ffprobe: str
    version: str = ""
    has_zscale: bool = False
    has_tonemap: bool = False
    has_colorspace: bool = False

    @property
    def can_tonemap(self) -> bool:
        return self.has_zscale and self.has_tonemap

    @property
    def major_version(self) -> Optional[int]:
        m = re.match(r"n?(\d+)", self.version)
        return int(m.group(1)) if m else None


def _exe(name: str) -> str:
    return name + ".exe" if os.name == "nt" else name


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):  # 用 PyInstaller 打包成 exe 時
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _run_capture(args: Sequence[str], timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(args),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )


def find_tools(ffmpeg: Optional[PathLike] = None) -> Tools:
    """尋找 ffmpeg 與 ffprobe。

    順序：參數指定 → 環境變數 FFMPEG_PATH → 程式資料夾內的 ffmpeg/bin、bin → 系統 PATH。
    參數或環境變數可以是 ffmpeg 執行檔本身，也可以是它所在的資料夾。
    """
    search_dirs: List[Path] = []
    explicit_ffmpeg: Optional[Path] = None
    for hint in (ffmpeg, os.environ.get("FFMPEG_PATH")):
        if not hint:
            continue
        p = Path(hint).expanduser()
        if p.is_file():
            explicit_ffmpeg = explicit_ffmpeg or p
            search_dirs.append(p.parent)
        else:
            search_dirs.append(p)
    app = _app_dir()
    search_dirs += [app / "ffmpeg" / "bin", app / "ffmpeg", app / "bin", app]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        search_dirs.append(Path(meipass))

    def locate(name: str) -> Optional[str]:
        for d in search_dirs:
            candidate = d / _exe(name)
            if candidate.is_file():
                return str(candidate)
        return shutil.which(name)

    ffmpeg_path = str(explicit_ffmpeg) if explicit_ffmpeg else locate("ffmpeg")
    ffprobe_path = locate("ffprobe")
    if not ffmpeg_path or not ffprobe_path:
        raise FFmpegNotFoundError(FFMPEG_INSTALL_HELP)

    tools = Tools(ffmpeg=ffmpeg_path, ffprobe=ffprobe_path)
    try:
        out = _run_capture([ffmpeg_path, "-hide_banner", "-version"]).stdout
        m = re.search(r"ffmpeg version (\S+)", out)
        tools.version = m.group(1) if m else ""
        filters = _run_capture([ffmpeg_path, "-hide_banner", "-filters"]).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise FFmpegNotFoundError(f"無法執行 ffmpeg（{ffmpeg_path}）：{exc}\n\n{FFMPEG_INSTALL_HELP}")
    tools.has_zscale = re.search(r"\szscale\s", filters) is not None
    tools.has_tonemap = re.search(r"\stonemap\s", filters) is not None
    tools.has_colorspace = re.search(r"\scolorspace\s", filters) is not None
    return tools


# --------------------------------------------------------------------------
# 讀取影片資訊
# --------------------------------------------------------------------------

@dataclass
class MediaInfo:
    path: Path
    duration: Optional[float]
    video_index: int
    video_codec: str
    width: int
    height: int
    pix_fmt: str
    bit_depth: int
    fps: Optional[float]
    color_transfer: str = ""
    color_primaries: str = ""
    color_space: str = ""
    color_range: str = ""
    rotation: int = 0
    dolby_vision: bool = False
    audio_index: Optional[int] = None
    audio_codec: Optional[str] = None
    audio_channels: int = 0
    creation_time: Optional[datetime] = None
    tags: Dict[str, str] = field(default_factory=dict)

    @property
    def is_hdr(self) -> bool:
        return self.color_transfer in HDR_TRANSFERS

    @property
    def hdr_label(self) -> Optional[str]:
        if not self.is_hdr:
            return None
        name = HDR_TRANSFERS[self.color_transfer]
        return f"Dolby Vision / {name}" if self.dolby_vision else name

    @property
    def display_size(self) -> Tuple[int, int]:
        """套用旋轉後實際看到的寬高（直拍影片寬高會對調）。"""
        if abs(self.rotation) % 180 == 90:
            return self.height, self.width
        return self.width, self.height

    def describe(self) -> str:
        codec = {"hevc": "HEVC (H.265)", "h264": "H.264"}.get(self.video_codec, self.video_codec.upper())
        w, h = self.display_size
        short = min(w, h)
        res = {2160: "4K", 1440: "1440p", 1080: "1080p", 720: "720p", 480: "480p"}.get(short, f"{w}x{h}")
        parts = [codec, res]
        if self.fps:
            parts.append(f"{self.fps:.0f}fps")
        if self.bit_depth > 8:
            parts.append(f"{self.bit_depth}-bit")
        if self.is_hdr:
            parts.append(f"HDR ({self.hdr_label})")
        if h > w:
            parts.append("直式")
        if self.duration:
            parts.append(format_duration(self.duration))
        if self.audio_index is None:
            parts.append("無音訊")
        return "，".join(parts)


def _parse_rate(value: Optional[str]) -> Optional[float]:
    if not value or value in ("0/0", "N/A"):
        return None
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            return float(num) / float(den) if float(den) else None
        return float(value)
    except ValueError:
        return None


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    """解析 "2024-05-01T04:34:56.000000Z" 或 Apple 的 "2024-05-01T12:34:56+0800"。"""
    if not value:
        return None
    v = value.strip().replace(" ", "T", 1)
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    v = re.sub(r"\.\d+", "", v)                       # 去掉小數秒（舊版 Python 只吃 6 位）
    v = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", v)   # +0800 → +08:00
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if dt.year < 1980:  # 1904 / 1970 這種是沒設定時間的預設值
        return None
    return dt


def _rotation(stream: dict) -> int:
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(round(float(side["rotation"])))
            except (TypeError, ValueError):
                pass
    rotate = (stream.get("tags") or {}).get("rotate")
    try:
        return int(rotate) if rotate else 0
    except ValueError:
        return 0


def _bit_depth(stream: dict) -> int:
    m = re.search(r"p(\d+)(?:le|be)?$", stream.get("pix_fmt") or "")
    if m:
        return int(m.group(1))
    raw = str(stream.get("bits_per_raw_sample") or "")
    return int(raw) if raw.isdigit() else 8


def probe(path: PathLike, tools: Tools) -> MediaInfo:
    path = Path(path)
    try:
        proc = _run_capture([
            tools.ffprobe, "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ], timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ConverterError(f"無法執行 ffprobe：{exc}")
    if proc.returncode != 0:
        lines = proc.stderr.strip().splitlines()
        detail = lines[-1] if lines else "未知錯誤"
        if detail.startswith(str(path) + ": "):
            detail = detail[len(str(path)) + 2:]
        raise ConverterError(f"無法讀取影片（檔案可能損壞或不是影片）：{detail}")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        raise ConverterError("ffprobe 回傳的資料無法解析")

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    videos = [
        s for s in streams
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
    ]
    if not videos:
        raise ConverterError("檔案裡找不到影像軌")
    v = videos[0]

    # iPhone 16 之後的「空間音訊」可能有 ffmpeg 不認得的 APAC 音軌，
    # 所以優先挑 AAC，其次挑第一條 ffmpeg 認得的音軌。
    audios = [
        s for s in streams
        if s.get("codec_type") == "audio" and s.get("codec_name") not in (None, "", "none", "unknown")
    ]
    audio = next((s for s in audios if s.get("codec_name") == "aac"), audios[0] if audios else None)

    duration = _parse_rate(fmt.get("duration")) or _parse_rate(v.get("duration"))
    tags = {str(k): str(val) for k, val in (fmt.get("tags") or {}).items()}
    lower_tags = {k.lower(): val for k, val in tags.items()}
    creation = (
        _parse_time(lower_tags.get("com.apple.quicktime.creationdate"))
        or _parse_time(lower_tags.get("creation_time"))
        or _parse_time((v.get("tags") or {}).get("creation_time"))
    )
    dolby_vision = any(
        "dovi" in str(side.get("side_data_type", "")).lower()
        for side in v.get("side_data_list") or []
    ) or v.get("codec_tag_string") in ("dvh1", "dvhe")

    return MediaInfo(
        path=path,
        duration=duration,
        video_index=int(v["index"]),
        video_codec=str(v.get("codec_name") or "unknown"),
        width=int(v.get("width") or 0),
        height=int(v.get("height") or 0),
        pix_fmt=str(v.get("pix_fmt") or ""),
        bit_depth=_bit_depth(v),
        fps=_parse_rate(v.get("avg_frame_rate")) or _parse_rate(v.get("r_frame_rate")),
        color_transfer=str(v.get("color_transfer") or ""),
        color_primaries=str(v.get("color_primaries") or ""),
        color_space=str(v.get("color_space") or ""),
        color_range=str(v.get("color_range") or ""),
        rotation=_rotation(v),
        dolby_vision=dolby_vision,
        audio_index=int(audio["index"]) if audio else None,
        audio_codec=str(audio.get("codec_name")) if audio else None,
        audio_channels=int(audio.get("channels") or 0) if audio else 0,
        creation_time=creation,
        tags=tags,
    )


# --------------------------------------------------------------------------
# 規劃要轉哪些檔、輸出到哪裡
# --------------------------------------------------------------------------

@dataclass
class Job:
    source: Path
    output: Path


def is_video_file(path: Path, extensions: Sequence[str] = VIDEO_EXTENSIONS) -> bool:
    # 開頭是 "." 的（例如 macOS 在隨身碟上產生的 ._IMG_0001.MOV）不是真的影片
    return path.suffix.lower() in extensions and not path.name.startswith(".")


def _scan_dir(base: Path, recursive: bool, skip_dir: Optional[Path],
              extensions: Sequence[str] = VIDEO_EXTENSIONS) -> Iterator[Path]:
    for root, dirs, files in os.walk(base):
        root_path = Path(root)
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith(".")
            and d != DEFAULT_OUTPUT_DIRNAME
            and (skip_dir is None or (root_path / d).resolve() != skip_dir)
        )
        for name in sorted(files):
            f = root_path / name
            if is_video_file(f, extensions):
                yield f
        if not recursive:
            break


def expand_inputs(
    inputs: Iterable[PathLike],
    recursive: bool = True,
    output_dir: Optional[PathLike] = None,
    extensions: Sequence[str] = VIDEO_EXTENSIONS,
) -> Tuple[List[Tuple[Path, Optional[Path]]], List[str]]:
    """把使用者給的檔案 / 資料夾展開成影片清單。

    回傳 ([(影片, 來源資料夾或 None)], 警告訊息)。來源資料夾用來在輸出時保留子資料夾結構。
    資料夾裡名為 converted 的子資料夾（本程式的預設輸出）會被略過。
    """
    skip_dir = Path(output_dir).expanduser().resolve() if output_dir else None
    entries: List[Tuple[Path, Optional[Path]]] = []
    warnings: List[str] = []
    seen = set()

    def add(f: Path, base: Optional[Path]) -> None:
        key = os.path.normcase(str(f))
        if key not in seen:
            seen.add(key)
            entries.append((f, base))

    for raw in inputs:
        p = Path(raw).expanduser()
        if p.is_dir():
            base = p.resolve()
            found = False
            for f in _scan_dir(base, recursive, skip_dir, extensions):
                add(f, base)
                found = True
            if not found:
                warnings.append(f"資料夾裡沒有找到影片：{p}")
        elif p.is_file():
            if is_video_file(p, extensions):
                add(p.resolve(), None)
            else:
                warnings.append(f"略過（不支援的檔案類型）：{p.name}")
        else:
            warnings.append(f"找不到檔案或資料夾：{p}")
    return entries, warnings


def assign_outputs(
    entries: Sequence[Tuple[Path, Optional[Path]]],
    output_dir: Optional[PathLike] = None,
) -> List[Job]:
    """決定每支影片的輸出路徑。

    沒有指定輸出資料夾：放在影片旁邊的 converted 資料夾。
    有指定：單一檔案直接放進去；從資料夾找到的影片保留原本的子資料夾結構。
    檔名衝突（例如 IMG_0001.MOV 和 IMG_0001.MP4）時自動加上 _1、_2。
    """
    out_root = Path(output_dir).expanduser().resolve() if output_dir else None
    used = set()
    jobs: List[Job] = []
    for src, base in entries:
        if out_root is None:
            dest_dir = src.parent / DEFAULT_OUTPUT_DIRNAME
        elif base is not None:
            dest_dir = out_root / src.parent.relative_to(base)
        else:
            dest_dir = out_root
        # 一律用小寫比較，避免在 Windows / macOS（不分大小寫）上互相覆蓋
        src_key = str(src).lower()
        candidate = dest_dir / (src.stem + OUTPUT_EXTENSION)
        n = 1
        while str(candidate).lower() in used or str(candidate).lower() == src_key:
            candidate = dest_dir / f"{src.stem}_{n}{OUTPUT_EXTENSION}"
            n += 1
        used.add(str(candidate).lower())
        jobs.append(Job(source=src, output=candidate))
    return jobs


def plan_jobs(
    inputs: Iterable[PathLike],
    output_dir: Optional[PathLike] = None,
    recursive: bool = True,
) -> Tuple[List[Job], List[str]]:
    entries, warnings = expand_inputs(inputs, recursive=recursive, output_dir=output_dir)
    return assign_outputs(entries, output_dir), warnings


# --------------------------------------------------------------------------
# 組 ffmpeg 指令
# --------------------------------------------------------------------------

@dataclass
class ConvertOptions:
    mode: str = "h264"            # "h264"：轉成 H.264（相容性最好）；"remux"：只換成 MP4 封裝
    crf: int = QUALITY_CRF["standard"]
    preset: str = "medium"
    max_resolution: Optional[int] = None   # 限制短邊，例如 1080 → 最多 1080p
    audio_bitrate: str = "192k"
    overwrite: bool = False

    def __post_init__(self) -> None:
        if self.mode not in ("h264", "remux"):
            raise ValueError(f"未知的轉檔方式：{self.mode}")
        if not 0 <= int(self.crf) <= 51:
            raise ValueError("CRF 必須介於 0 到 51")
        if self.preset not in SPEED_PRESETS:
            raise ValueError(f"未知的編碼速度：{self.preset}")


@dataclass
class Plan:
    args: List[str]
    notes: List[str]
    copy_video: bool


def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def target_size(info: MediaInfo, max_resolution: Optional[int]) -> Optional[Tuple[int, int]]:
    """需要縮小時回傳 (寬, 高)（已套用旋轉），不需要時回傳 None。"""
    w, h = info.display_size
    if not max_resolution or not w or not h or min(w, h) <= max_resolution:
        return None
    if w <= h:
        return max_resolution, _even(h * max_resolution / w)
    return _even(w * max_resolution / h), max_resolution


def hdr_to_sdr_filter(info: MediaInfo) -> str:
    """HDR (HLG / PQ, BT.2020) → SDR (BT.709) 的 zscale + tonemap 濾鏡鏈。

    明確指定輸入色彩參數，避免 zscale 出現 "no path between colorspaces"。
    """
    matrix = "bt2020c" if info.color_space == "bt2020c" else "bt2020nc"
    rng = "pc" if info.color_range == "pc" else "tv"
    return (
        f"zscale=tin={info.color_transfer}:min={matrix}:pin=bt2020:rin={rng}"
        f":t=linear:p=bt2020:npl=100,"
        "format=gbrpf32le,"
        "zscale=p=bt709,"
        f"tonemap=tonemap={TONEMAP_ALGORITHM}:param={TONEMAP_PARAM}:desat=0,"
        "zscale=t=bt709:m=bt709:r=tv"
    )


def build_plan(info: MediaInfo, options: ConvertOptions, output: PathLike, tools: Tools) -> Plan:
    notes: List[str] = []
    args: List[str] = [
        tools.ffmpeg, "-hide_banner", "-nostdin", "-y",
        "-loglevel", "error", "-progress", "pipe:1", "-nostats",
        "-i", str(info.path),
        "-map", f"0:{info.video_index}",
    ]
    if info.audio_index is not None:
        args += ["-map", f"0:{info.audio_index}"]
    # 保留拍攝日期、GPS 位置、機型等資訊；但不要把舊檔的 QuickTime 品牌標籤抄進 MP4
    args += ["-map_metadata", "0"]
    for stale_key in ("major_brand", "minor_version", "compatible_brands"):
        args += ["-metadata", f"{stale_key}="]

    copy_video = False
    if options.mode == "remux":
        copy_video = True
        args += ["-c:v", "copy"]
        if info.video_codec == "hevc":
            args += ["-tag:v", "hvc1"]  # Apple 裝置要 hvc1 標記才能播放 HEVC MP4
        if info.dolby_vision:
            args += ["-strict", "unofficial"]  # 保留 Dolby Vision 設定
        notes.append("只換成 MP4 封裝，影像不重新編碼（畫質不變、速度最快）")
        if info.video_codec == "hevc":
            notes.append("提醒：影像仍是 HEVC，部分 Windows 電腦或舊裝置可能無法播放")
    else:
        size = target_size(info, options.max_resolution)
        already_compatible = (
            info.video_codec == "h264"
            and info.bit_depth <= 8
            and not info.is_hdr
            and info.pix_fmt in ("yuv420p", "yuvj420p")
        )
        if already_compatible and size is None:
            copy_video = True
            args += ["-c:v", "copy"]
            notes.append("影片已經是 H.264，直接複製影像（不損失畫質）")
        else:
            filters: List[str] = []
            color_args: List[str] = []
            if size:
                filters.append(f"scale={size[0]}:{size[1]}:flags=lanczos")
                notes.append(f"解析度縮小為 {size[0]}x{size[1]}")
            if info.is_hdr:
                if tools.can_tonemap:
                    filters.append(hdr_to_sdr_filter(info))
                    notes.append(f"HDR ({info.hdr_label}) → SDR 色調映射，避免顏色發白、偏灰")
                elif tools.has_colorspace:
                    filters.append("colorspace=all=bt709:iall=bt2020:itrc=bt2020-10")
                    notes.append("警告：這個 ffmpeg 沒有 zscale 濾鏡，改用簡易 HDR 轉換，顏色可能略偏灰")
                else:
                    notes.append("警告：這個 ffmpeg 無法做 HDR 轉換，顏色可能發白")
                color_args = [
                    "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-colorspace", "bt709", "-color_range", "tv",
                ]
            filters.append("format=yuv420p")
            args += ["-vf", ",".join(filters)]
            args += [
                "-c:v", "libx264", "-preset", options.preset, "-crf", str(options.crf),
                "-profile:v", "high", "-pix_fmt", "yuv420p",
            ]
            args += color_args
            # 保留 iPhone 的可變影格率時間戳，不補幀也不丟幀
            major = tools.major_version
            args += ["-vsync", "vfr"] if major is not None and major < 5 else ["-fps_mode", "vfr"]
            src = {"hevc": "HEVC"}.get(info.video_codec, info.video_codec.upper())
            notes.append(f"影像 {src} → H.264（CRF {options.crf}，速度 {options.preset}）")

    if info.audio_index is None:
        args += ["-an"]
        notes.append("來源沒有可用的音訊")
    elif info.audio_codec in COPYABLE_AUDIO:
        args += ["-c:a", "copy"]
    else:
        args += ["-c:a", "aac", "-b:a", options.audio_bitrate]
        notes.append(f"音訊 {info.audio_codec} → AAC {options.audio_bitrate}")

    args += [
        "-max_muxing_queue_size", "4096",
        "-f", "mp4",
        # faststart：網頁 / 手機可以邊下載邊播放；use_metadata_tags：保留 Apple 的拍攝資訊
        "-movflags", "+faststart+use_metadata_tags",
        str(output),
    ]
    return Plan(args=args, notes=notes, copy_video=copy_video)


def command_to_string(args: Sequence[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(list(args))
    return " ".join(shlex.quote(a) for a in args)


# --------------------------------------------------------------------------
# 執行轉檔
# --------------------------------------------------------------------------

@dataclass
class Progress:
    fraction: Optional[float]   # 0.0 ~ 1.0，不知道長度時為 None
    position: float             # 已處理的秒數
    speed: Optional[float]      # 例如 2.5 代表 2.5 倍速
    elapsed: float
    eta: Optional[float]        # 預估剩餘秒數


@dataclass
class ConvertResult:
    job: Job
    status: str                 # "done" 或 "skipped"
    message: str = ""
    notes: List[str] = field(default_factory=list)
    elapsed: float = 0.0
    output_size: int = 0


def _make_progress(state: Dict[str, str], duration: Optional[float], elapsed: float) -> Progress:
    raw = state.get("out_time_us") or state.get("out_time_ms") or ""
    position = max(0.0, int(raw) / 1_000_000) if re.fullmatch(r"-?\d+", raw) else 0.0
    speed_raw = state.get("speed", "").strip().rstrip("x")
    try:
        speed: Optional[float] = float(speed_raw)
    except ValueError:
        speed = None
    fraction: Optional[float] = None
    if duration:
        fraction = min(1.0, position / duration)
    if state.get("progress") == "end":
        fraction = 1.0
    eta = None
    if fraction is not None and 0.01 < fraction < 1.0:
        eta = elapsed * (1.0 - fraction) / fraction
    elif fraction == 1.0:
        eta = 0.0
    return Progress(fraction=fraction, position=position, speed=speed, elapsed=elapsed, eta=eta)


def run_ffmpeg(
    args: Sequence[str],
    duration: Optional[float] = None,
    progress: Optional[Callable[[Progress], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """執行 ffmpeg（需帶 -progress pipe:1），失敗時丟出 ConverterError。"""
    try:
        proc = subprocess.Popen(
            list(args),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=_NO_WINDOW,
        )
    except OSError as exc:
        raise ConverterError(f"無法執行 ffmpeg：{exc}")

    err_tail: deque = deque(maxlen=40)
    cancelled = threading.Event()

    def drain_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            if line.strip():
                err_tail.append(line.rstrip())

    def watch_cancel() -> None:
        assert cancel_event is not None
        while proc.poll() is None:
            if cancel_event.wait(0.2):
                cancelled.set()
                proc.terminate()
                return

    threads = [threading.Thread(target=drain_stderr, daemon=True)]
    if cancel_event is not None:
        threads.append(threading.Thread(target=watch_cancel, daemon=True))
    for t in threads:
        t.start()

    start = time.monotonic()
    state: Dict[str, str] = {}
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            key, sep, value = line.strip().partition("=")
            if not sep:
                continue
            state[key] = value
            if key == "progress" and progress is not None:
                progress(_make_progress(state, duration, time.monotonic() - start))
        proc.wait()
    except BaseException:
        # 例如按下 Ctrl+C，或進度回呼出錯：確保 ffmpeg 不會留在背景
        proc.kill()
        proc.wait()
        raise
    finally:
        for t in threads:
            t.join(timeout=5)

    if cancelled.is_set():
        raise ConversionCancelled("已取消")
    if proc.returncode != 0:
        detail = "\n".join(list(err_tail)[-12:]) or f"結束代碼 {proc.returncode}"
        raise ConverterError(f"ffmpeg 轉檔失敗：\n{detail}")


def convert(
    job: Job,
    options: ConvertOptions,
    tools: Tools,
    progress: Optional[Callable[[Progress], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    info: Optional[MediaInfo] = None,
    on_plan: Optional[Callable[[MediaInfo, Plan], None]] = None,
) -> ConvertResult:
    """轉一支影片。先寫到 .part 暫存檔，成功後才改成正式檔名，失敗或取消就刪掉。"""
    start = time.monotonic()
    if job.output.exists() and not options.overwrite:
        return ConvertResult(job=job, status="skipped", message="輸出檔已存在，略過")

    info = info or probe(job.source, tools)
    job.output.parent.mkdir(parents=True, exist_ok=True)
    tmp = job.output.with_name(job.output.name + ".part")
    plan = build_plan(info, options, tmp, tools)
    if on_plan is not None:
        on_plan(info, plan)

    try:
        run_ffmpeg(plan.args, info.duration, progress, cancel_event)
        os.replace(tmp, job.output)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise

    # 把檔案時間設成拍攝時間，照片 / 檔案管理程式依日期排序時才不會亂掉
    try:
        ts = info.creation_time.timestamp() if info.creation_time else job.source.stat().st_mtime
        os.utime(job.output, (ts, ts))
    except OSError:
        pass

    return ConvertResult(
        job=job,
        status="done",
        notes=plan.notes,
        elapsed=time.monotonic() - start,
        output_size=job.output.stat().st_size,
    )


# --------------------------------------------------------------------------
# 顯示用的小工具
# --------------------------------------------------------------------------

def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "--:--"
    total = int(round(max(0.0, seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_size(num_bytes: float) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"
