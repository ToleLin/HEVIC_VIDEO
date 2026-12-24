"""把 iPhone 影片播放器與轉檔工具打包成 Windows 執行檔（.exe），並附上 ffmpeg 與 mpv 播放核心。

在 Windows 的專案資料夾執行（或直接雙擊 build_exe.bat）：

    py -3 -m pip install pyinstaller tkinterdnd2 mpv py7zr
    py -3 packaging\\build_exe.py

完成後會得到：

    dist\\iPhoneVideoConverter\\                         整個資料夾就是程式，雙擊 iPhone影片播放器.exe
    dist\\iPhoneVideoConverter-<版本>-windows-x64.zip     要分享給別人時傳這個 zip

ffmpeg（轉檔用）與 libmpv（播放用）會自動下載並放進資料夾，使用的人不需要另外安裝任何東西。
加上 --smoke-test 會在打包後實際用 exe 播放並轉一支測試影片，確認可以正常運作。
（在 macOS / Linux 上也能執行，會產生當地的執行檔，主要用來測試打包設定。）
"""

from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from iphone_converter import __version__  # noqa: E402

APP_DIR_NAME = "iPhoneVideoConverter"
PLAYER_NAME = "iPhone影片播放器"
GUI_NAME = "iPhone影片轉檔"
CLI_NAME = "iphone-convert"
SPEC = ROOT / "packaging" / "iphone_converter.spec"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
IS_WINDOWS = sys.platform.startswith("win")
EXE_SUFFIX = ".exe" if IS_WINDOWS else ""

# Windows 版 ffmpeg（GPL，含 x264、x265 與 HDR 轉換需要的 zscale）。依序嘗試，第一個能用的就採用：
#   1. BtbN 的最新「穩定版」shared 版本（ffmpeg 與 ffprobe 共用 DLL，體積約為 static 版的一半）
#   2. gyan.dev 的 release essentials
#   3. BtbN 的開發版（master）shared 版本
BTBN_RELEASE_API = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/tags/latest"
FALLBACK_FFMPEG_URLS = (
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl-shared.zip",
)

# Windows 版 libmpv（播放核心，內含 libmpv-2.dll 的開發套件）。依序嘗試這些常用的自動建置版本。
MPV_RELEASE_APIS = (
    "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest",
    "https://api.github.com/repos/zhongfly/mpv-winbuild/releases/latest",
)
MPV_ASSET_PATTERN = r"mpv-dev-x86_64-\d{8}-git-[0-9a-f]+\.7z"
MPV_DLL = "libmpv-2.dll"

USAGE_TEXT = """iPhone 影片播放器與轉檔工具 {version}

【播放影片】
雙擊「{player}.exe」，按「開啟影片」或直接把影片拖進視窗就能播放，不用轉檔。
支援 iPhone 的 HEVC (H.265)、杜比視界 / HDR、直拍影片。
也可以在 .MOV 檔按右鍵 →「開啟檔案」→ 選擇其他應用程式 → 選「{player}.exe」，以後雙擊影片就會用它播放。
快捷鍵：空白鍵 播放/暫停、← → 倒退/快轉 5 秒、↑ ↓ 音量、F 全螢幕、Esc 離開全螢幕、N / P 下一部 / 上一部、
        M 靜音、, . 逐格倒退 / 前進。滑鼠：在畫面上點一下暫停、點兩下全螢幕、滾輪調音量。

【轉成 MP4】
在播放器按「轉成 MP4…」，或雙擊「{gui}.exe」開啟轉檔視窗。
轉好的影片預設放在原影片旁邊的「converted」資料夾，原始影片不會被修改。

【命令列（進階）】
{cli}.exe 影片或資料夾 [-o 輸出資料夾] [-r 1080] [-q small]
完整說明：{cli}.exe --help

【注意】
・請保持整個資料夾完整，不要只把 exe 單獨複製出去（_internal、mpv 與 ffmpeg 資料夾都是必要的）。
・第一次執行時 Windows 可能顯示「Windows 已保護您的電腦」，按「其他資訊」→「仍要執行」即可。
・影片畫面一片黑時，可以先更新顯示卡驅動程式。
・ffmpeg 與 mpv 資料夾裡的程式依 GPL 授權散布，授權條款見各資料夾內的說明，
  原始碼可在 https://ffmpeg.org/download.html 與 https://github.com/mpv-player/mpv 取得。
"""


SUMMARY: List[str] = []  # 重點結果，最後顯示在 GitHub Actions 的執行頁面


def log(msg: str) -> None:
    print(msg, flush=True)


def note(msg: str) -> None:
    """顯示並記錄為重點結果。"""
    log(msg)
    SUMMARY.append(msg.strip())


def publish_summary(ok: bool) -> None:
    """在 GitHub Actions 上執行時，把重點結果寫到執行頁面的摘要與註記。"""
    if not os.environ.get("GITHUB_ACTIONS") or not SUMMARY:
        return
    title = "打包成功" if ok else "打包失敗"
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write(f"### {title}\n\n```\n" + "\n".join(SUMMARY) + "\n```\n")
    message = "\n".join(SUMMARY).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{'notice' if ok else 'error'} title={title}::{message}", flush=True)


def platform_tag() -> str:
    machine = platform.machine().lower()
    if IS_WINDOWS:
        return "windows-" + ("x64" if machine in ("amd64", "x86_64") else machine)
    if sys.platform == "darwin":
        return "macos-" + machine
    return "linux-" + machine


# ---------------------------------------------------------------- ffmpeg

def _download(url: str, dest: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "iphone-video-converter-build"})
    with urllib.request.urlopen(request, timeout=60) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done, next_report = 0, 0.0
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total and done / total >= next_report:
                log(f"  下載中… {done / total:4.0%}（{done / 1e6:.0f} / {total / 1e6:.0f} MB）")
                next_report += 0.2


def _github_release_assets(api_url: str) -> List[dict]:
    headers = {"User-Agent": "iphone-video-converter-build", "Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:  # 在 GitHub Actions 上避免 API 次數限制
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(api_url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as resp:
        return list(json.load(resp).get("assets", []))


def _btbn_release_url() -> str:
    """從 GitHub 查出 BtbN 最新穩定版（例如 n8.0）的 win64 GPL shared 下載網址。"""
    assets = _github_release_assets(BTBN_RELEASE_API)
    best: Optional[Tuple[Tuple[int, int], str]] = None
    for asset in assets:
        m = re.fullmatch(r"ffmpeg-n(\d+)\.(\d+)-latest-win64-gpl-shared-\d+\.\d+\.zip", asset.get("name", ""))
        if m:
            version = (int(m.group(1)), int(m.group(2)))
            if best is None or version > best[0]:
                best = (version, asset["browser_download_url"])
    if best is None:
        raise RuntimeError("清單裡找不到穩定版的 win64-gpl-shared 檔案")
    return best[1]


def ffmpeg_sources() -> List[str]:
    urls: List[str] = []
    try:
        urls.append(_btbn_release_url())
    except Exception as exc:
        log(f"無法取得 BtbN 穩定版清單（{exc}），改用備用來源")
    return urls + list(FALLBACK_FFMPEG_URLS)


def _extract_ffmpeg(archive: Path, target: Path) -> None:
    """從 ffmpeg 壓縮檔取出 bin/ffmpeg.exe、bin/ffprobe.exe、shared 版的 DLL 與授權檔。"""
    if target.exists():
        shutil.rmtree(target)
    (target / "bin").mkdir(parents=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            parts = info.filename.split("/")
            name = parts[-1]
            if info.is_dir() or not name:
                continue
            in_bin = len(parts) >= 2 and parts[-2] == "bin"
            if in_bin and name.lower() in ("ffmpeg.exe", "ffprobe.exe"):
                dest = target / "bin" / name.lower()
            elif in_bin and name.lower().endswith(".dll"):
                dest = target / "bin" / name
            elif len(parts) == 2 and (name.upper().startswith("LICENSE") or name.upper().startswith("README")):
                dest = target / name
            else:
                continue
            with zf.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
    missing = [n for n in ("ffmpeg.exe", "ffprobe.exe") if not (target / "bin" / n).exists()]
    if missing:
        raise RuntimeError(f"壓縮檔裡找不到 {', '.join(missing)}")


def get_windows_ffmpeg() -> Path:
    """下載（或使用已快取的）Windows 版 ffmpeg，回傳含 bin/ 的資料夾。"""
    cache = BUILD / "ffmpeg-cache"
    target = cache / "ffmpeg"
    if (target / "bin" / "ffmpeg.exe").exists() and (target / "bin" / "ffprobe.exe").exists():
        if not ffmpeg_report(target)[1]:
            log(f"使用已下載的 ffmpeg：{target}")
            note(f"ffmpeg 版本：{ffmpeg_report(target)[0]}")
            return target
    cache.mkdir(parents=True, exist_ok=True)
    errors: List[str] = []
    for url in ffmpeg_sources():
        archive = cache / url.rsplit("/", 1)[-1]
        log(f"下載 ffmpeg：{url}")
        try:
            _download(url, archive)
            _extract_ffmpeg(archive, target)
            archive.unlink()
            version, missing = ffmpeg_report(target)
            note(f"ffmpeg 來源：{url}")
            note(f"ffmpeg 版本：{version}")
            if missing:
                raise RuntimeError(f"缺少 {', '.join(missing)}")
            return target
        except Exception as exc:  # 換下一個來源
            errors.append(f"{url}：{exc}")
            note(f"ffmpeg 來源無法使用：{url}（{exc}）")
            shutil.rmtree(target, ignore_errors=True)
    raise SystemExit("無法下載 ffmpeg：\n" + "\n".join(errors) + "\n可以手動下載後用 --ffmpeg-dir 指定。")


def _extract_from_7z(archive: Path, member: str, dest_dir: Path) -> Path:
    """從 .7z 取出指定檔名的檔案。先用 py7zr，不行再用 7-Zip（GitHub 的 Windows 環境內建）。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    errors: List[str] = []
    with tempfile.TemporaryDirectory(prefix="mpv-extract-") as tmp:
        try:
            import py7zr  # type: ignore[import-not-found]

            with py7zr.SevenZipFile(archive) as z:
                names = [n for n in z.getnames() if n.replace("\\", "/").split("/")[-1].lower() == member.lower()]
                if not names:
                    raise RuntimeError(f"壓縮檔裡沒有 {member}")
                z.extract(path=tmp, targets=names[:1])
            note("libmpv 解壓縮：py7zr")
        except Exception as exc:
            errors.append(f"py7zr：{exc}")
            gc.collect()  # py7zr 開檔失敗時可能留著檔案代碼，Windows 上會擋住後續的刪除
            seven = shutil.which("7z") or shutil.which("7za")
            default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe"
            if not seven and default.exists():
                seven = str(default)
            if not seven:
                raise RuntimeError("無法解壓縮 .7z（" + "；".join(errors) + "），請安裝 py7zr 或 7-Zip")
            subprocess.run([seven, "e", str(archive), f"-o{tmp}", member, "-r", "-y"],
                           check=True, capture_output=True)
            note(f"libmpv 解壓縮：7-Zip（py7zr 無法使用：{exc}）")
        found = [p for p in Path(tmp).rglob("*") if p.name.lower() == member.lower()]
        if not found:
            raise RuntimeError(f"解壓縮後找不到 {member}")
        target = dest_dir / member
        shutil.copy2(found[0], target)
        return target


def get_windows_mpv() -> Path:
    """下載（或使用已快取的）Windows 版 libmpv，回傳含 libmpv-2.dll 的資料夾。"""
    cache = BUILD / "mpv-cache"
    target = cache / "mpv"
    if (target / MPV_DLL).exists():
        log(f"使用已下載的 libmpv：{target}")
        return target
    cache.mkdir(parents=True, exist_ok=True)
    errors: List[str] = []
    for api in MPV_RELEASE_APIS:
        try:
            assets = _github_release_assets(api)
            asset = next((a for a in assets if re.fullmatch(MPV_ASSET_PATTERN, a.get("name", ""))), None)
            if asset is None:
                raise RuntimeError("最新版裡找不到 x86_64 的 mpv-dev 檔案")
            url = asset["browser_download_url"]
            archive = cache / asset["name"]
            log(f"下載 libmpv：{url}")
            _download(url, archive)
            if target.exists():
                shutil.rmtree(target)
            dll = _extract_from_7z(archive, MPV_DLL, target)
            try:  # 刪不掉只是多佔一點空間，不影響打包結果
                archive.unlink()
            except OSError:
                pass
            note(f"libmpv 來源：{url}")
            note(f"libmpv 大小：{dll.stat().st_size / 1e6:.0f} MB")
            return target
        except Exception as exc:
            errors.append(f"{api}：{exc}")
            note(f"libmpv 來源無法使用：{api}（{exc}）")
            shutil.rmtree(target, ignore_errors=True)
    raise SystemExit("無法下載 libmpv：\n" + "\n".join(errors) + "\n可以手動下載後用 --mpv-dir 指定。")


def prepare_mpv(args: argparse.Namespace) -> Optional[Path]:
    """回傳要放進程式資料夾的 libmpv 資料夾，不放就回傳 None（會改用系統上安裝的 libmpv）。"""
    if args.no_mpv:
        return None
    if args.mpv_dir:
        src = Path(args.mpv_dir).resolve()
        dlls = [p for p in src.iterdir() if p.name.lower() in ("libmpv-2.dll", "mpv-2.dll", "mpv-1.dll")]
        if not dlls:
            raise SystemExit(f"{src} 裡找不到 libmpv-2.dll")
        target = BUILD / "mpv-custom"
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for dll in dlls:
            shutil.copy2(dll, target / dll.name)
        return target
    if IS_WINDOWS:
        return get_windows_mpv()
    log("注意：非 Windows 環境預設不放入 libmpv（會使用系統上安裝的 libmpv）。")
    return None


def prepare_ffmpeg(args: argparse.Namespace) -> Optional[Path]:
    """回傳要放進程式資料夾的 ffmpeg 資料夾（含 bin/），不放就回傳 None。"""
    if args.no_ffmpeg:
        return None
    if args.ffmpeg_dir:
        src = Path(args.ffmpeg_dir).resolve()
        bin_dir = src / "bin" if (src / "bin").is_dir() else src
        target = BUILD / "ffmpeg-custom"
        if target.exists():
            shutil.rmtree(target)
        (target / "bin").mkdir(parents=True)
        for name in ("ffmpeg", "ffprobe"):
            exe = bin_dir / (name + EXE_SUFFIX)
            if not exe.is_file():
                raise SystemExit(f"找不到 {exe}")
            shutil.copy2(exe, target / "bin" / exe.name)
        if IS_WINDOWS:  # shared 版 ffmpeg 需要旁邊的 DLL
            for dll in bin_dir.glob("*.dll"):
                shutil.copy2(dll, target / "bin" / dll.name)
        for extra in list(src.glob("LICENSE*")) + list(src.glob("README*")):
            shutil.copy2(extra, target / extra.name)
        check_ffmpeg(target)
        return target
    if IS_WINDOWS:
        return get_windows_ffmpeg()
    log("注意：非 Windows 環境預設不放入 ffmpeg（會使用系統上安裝的 ffmpeg）。")
    return None


def ffmpeg_report(ffmpeg_dir: Path) -> Tuple[str, List[str]]:
    """回傳 (版本字串, 缺少的必要功能)。HDR 轉換需要 zscale 與 tonemap，編碼需要 libx264。"""
    ffmpeg = str(ffmpeg_dir / "bin" / ("ffmpeg" + EXE_SUFFIX))

    def output(*args: str) -> str:
        return subprocess.run([ffmpeg, "-hide_banner", *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=True).stdout

    version = output("-version").splitlines()
    filters, encoders = output("-filters"), output("-encoders")
    missing = [name for name, text in (("zscale", filters), ("tonemap", filters), ("libx264", encoders))
               if f" {name} " not in text]
    return (version[0] if version else "ffmpeg 版本不明"), missing


def check_ffmpeg(ffmpeg_dir: Path) -> None:
    version, missing = ffmpeg_report(ffmpeg_dir)
    note(f"ffmpeg 版本：{version}")
    if missing:
        raise SystemExit(f"這個 ffmpeg 缺少必要功能：{', '.join(missing)}，請改用完整版 ffmpeg。")


# ---------------------------------------------------------------- 打包

def run_pyinstaller() -> Path:
    if importlib.util.find_spec("PyInstaller") is None:
        raise SystemExit("尚未安裝 PyInstaller，請先執行：py -3 -m pip install pyinstaller tkinterdnd2 mpv py7zr")
    if importlib.util.find_spec("mpv") is None:
        raise SystemExit("尚未安裝 python-mpv（播放器需要），請先執行：py -3 -m pip install mpv")
    if importlib.util.find_spec("tkinterdnd2") is None:
        log("注意：沒有安裝 tkinterdnd2，打包出來的程式不能把檔案拖進視窗（拖到 exe 上仍可以）。")

    env = dict(os.environ, PYTHONUTF8="1")  # 讓 PyInstaller 的記錄可以顯示中文檔名
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"), str(SPEC)]
    log("執行 PyInstaller…")
    subprocess.run(cmd, check=True, env=env, cwd=str(ROOT))
    app_dir = DIST / APP_DIR_NAME
    for name in (PLAYER_NAME, GUI_NAME, CLI_NAME):
        if not (app_dir / (name + EXE_SUFFIX)).exists():
            raise SystemExit(f"打包失敗：找不到 {name}{EXE_SUFFIX}")
    return app_dir


def finish_app_dir(app_dir: Path, ffmpeg_dir: Optional[Path], mpv_dir: Optional[Path]) -> None:
    if ffmpeg_dir is not None:
        target = app_dir / "ffmpeg"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(ffmpeg_dir, target)
        note(f"ffmpeg 大小：{folder_size(target) / 1e6:.0f} MB")
    if mpv_dir is not None:
        target = app_dir / "mpv"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(mpv_dir, target)
        with open(target / "README.txt", "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write("libmpv（mpv 播放核心）依 GPL 授權散布。\n"
                    "授權條款與原始碼：https://github.com/mpv-player/mpv\n")
    text = USAGE_TEXT.format(version=__version__, player=PLAYER_NAME, gui=GUI_NAME, cli=CLI_NAME)
    with open(app_dir / "使用說明.txt", "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(text)


def make_zip(app_dir: Path) -> Path:
    base = DIST / f"{APP_DIR_NAME}-{__version__}-{platform_tag()}"
    zip_path = Path(base.as_posix() + ".zip")
    if zip_path.exists():
        zip_path.unlink()
    shutil.make_archive(str(base), "zip", root_dir=str(DIST), base_dir=app_dir.name)
    return zip_path


def folder_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


# ---------------------------------------------------------------- 打包後自我測試

def smoke_test(app_dir: Path, bundled: bool) -> None:
    """實際執行打包好的三個執行檔：轉檔、開轉檔視窗、播放一支模擬 iPhone HDR 影片。"""
    log("\n=== 打包後測試 ===")
    cli = app_dir / (CLI_NAME + EXE_SUFFIX)
    gui = app_dir / (GUI_NAME + EXE_SUFFIX)
    ffmpeg_bin = app_dir / "ffmpeg" / "bin"
    ffmpeg = ffmpeg_bin / ("ffmpeg" + EXE_SUFFIX) if bundled else Path(shutil.which("ffmpeg") or "ffmpeg")
    ffprobe = ffmpeg_bin / ("ffprobe" + EXE_SUFFIX) if bundled else Path(shutil.which("ffprobe") or "ffprobe")
    run_kw = dict(capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

    out = subprocess.run([str(cli), "--version"], **run_kw)
    note(f"[1] {CLI_NAME} --version → {out.stdout.strip()}")
    if out.returncode != 0 or __version__ not in out.stdout:
        raise SystemExit(f"命令列版無法執行：{out.stdout}{out.stderr}")

    with tempfile.TemporaryDirectory(prefix="iphone-smoke-") as tmp:
        tmp_path = Path(tmp)
        src = tmp_path / "影片" / "IMG_0001.MOV"
        src.parent.mkdir()
        subprocess.run([
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=6",
            "-f", "lavfi", "-i", "sine=d=6", "-vf", "format=yuv420p10le",
            "-c:v", "libx265", "-x265-params",
            "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:log-level=error",
            "-tag:v", "hvc1", "-c:a", "aac", "-shortest",
            "-metadata", "creation_time=2024-05-01T04:34:56Z", "-f", "mov", str(src),
        ], check=True, **run_kw)

        # 從別的資料夾執行，確認 exe 找的是自己旁邊的 ffmpeg，而不是目前資料夾
        out = subprocess.run([str(cli), str(src.parent), "-o", str(tmp_path / "out"), "--preset", "ultrafast"],
                             cwd=str(tmp_path), **run_kw)
        note(f"[2] {CLI_NAME} 轉檔 → 結束代碼 {out.returncode}")
        log("    " + out.stdout.strip().replace("\n", "\n    "))
        result = tmp_path / "out" / "IMG_0001.mp4"
        if out.returncode != 0 or not result.exists():
            raise SystemExit(f"命令列版轉檔失敗：\n{out.stdout}\n{out.stderr}")
        if bundled and str(ffmpeg_bin) not in out.stdout:
            raise SystemExit("命令列版沒有使用程式資料夾裡的 ffmpeg")
        probe = subprocess.run([str(ffprobe), "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=codec_name,pix_fmt,color_transfer", "-of", "csv=p=0", str(result)],
                               **run_kw).stdout.strip()
        note(f"    輸出格式：{probe}")
        if probe != "h264,yuv420p,bt709":
            raise SystemExit(f"輸出格式不正確：{probe}")

        if not IS_WINDOWS and not os.environ.get("DISPLAY"):
            log("[3] 沒有螢幕（DISPLAY），略過視窗版測試")
        else:
            report = tmp_path / "gui_report.txt"
            env = dict(os.environ, IPHONE_CONVERTER_SMOKE_TEST=str(report))
            started = time.monotonic()
            subprocess.run([str(gui), str(src)], env=env, cwd=str(tmp_path), timeout=120)
            text = report.read_text(encoding="utf-8") if report.exists() else ""
            note(f"[3] {GUI_NAME} 視窗版（{time.monotonic() - started:.1f} 秒）→")
            for line in text.strip().splitlines():
                note("    " + line)
            expected = ["can_tonemap=True", "items=1", "info=HEVC"]
            if bundled:
                expected.append(f"ffmpeg={ffmpeg_bin}")
            problems = [e for e in expected if e not in text]
            if problems:
                raise SystemExit(f"視窗版自我檢查失敗，缺少：{problems}")

            # 播放器：實際播放直拍 HDR 影片，確認畫面有畫出來、全螢幕與轉檔視窗都能開
            player = app_dir / (PLAYER_NAME + EXE_SUFFIX)
            report = tmp_path / "player_report.txt"
            env = dict(os.environ, IPHONE_CONVERTER_SMOKE_TEST=str(report))
            portrait = tmp_path / "影片" / "IMG_0002.MOV"
            subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-display_rotation", "90",
                            "-i", str(src), "-c", "copy", "-f", "mov", str(portrait)], check=True, **run_kw)
            started = time.monotonic()
            subprocess.run([str(player), str(portrait)], env=env, cwd=str(tmp_path), timeout=180)
            text = report.read_text(encoding="utf-8") if report.exists() else ""
            note(f"[4] {PLAYER_NAME}（{time.monotonic() - started:.1f} 秒）→")
            for line in text.strip().splitlines():
                note("    " + line)
            values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
            problems = [f"{k}={v}" for k, v in (("player_ok", "True"), ("playing", "True"), ("gamma", "hlg"),
                                                  ("fullscreen_toggle", "ok"), ("converter_window", "ok"))
                        if values.get(k) != v]
            if "直式" not in values.get("info", ""):
                problems.append("info 應標示直式")
            try:
                if float(values.get("brightness", "0")) <= 10:
                    problems.append("畫面是黑的")
            except ValueError:
                problems.append("無法讀取畫面亮度")
            if bundled and values.get("converter_ffmpeg", "") != str(ffmpeg_bin / ("ffmpeg" + EXE_SUFFIX)):
                problems.append("轉檔視窗沒有使用程式資料夾裡的 ffmpeg")
            if problems:
                raise SystemExit(f"播放器自我檢查失敗：{problems}")
    note("打包後測試全部通過")


# ---------------------------------------------------------------- main

def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="把 iPhone 影片轉檔工具打包成執行檔（含 ffmpeg）")
    parser.add_argument("--ffmpeg-dir", help="使用這個資料夾裡的 ffmpeg / ffprobe，不自動下載")
    parser.add_argument("--no-ffmpeg", action="store_true", help="不要放入 ffmpeg（使用者需自行安裝）")
    parser.add_argument("--mpv-dir", help="使用這個資料夾裡的 libmpv-2.dll，不自動下載")
    parser.add_argument("--no-mpv", action="store_true", help="不要放入 libmpv（播放器會改用系統上的 libmpv）")
    parser.add_argument("--smoke-test", action="store_true", help="打包後實際執行 exe 轉一支測試影片")
    args = parser.parse_args(argv)

    log(f"iPhone 影片播放器與轉檔工具 {__version__}：打包 {platform_tag()} 版本")
    ffmpeg_dir = prepare_ffmpeg(args)
    mpv_dir = prepare_mpv(args)
    app_dir = run_pyinstaller()
    finish_app_dir(app_dir, ffmpeg_dir, mpv_dir)
    zip_path = make_zip(app_dir)
    if args.smoke_test:
        smoke_test(app_dir, bundled=ffmpeg_dir is not None)

    log("\n完成！")
    note(f"程式資料夾：{app_dir}（{folder_size(app_dir) / 1e6:.0f} MB）")
    note(f"分享用 zip：{zip_path.name}（{zip_path.stat().st_size / 1e6:.0f} MB）")
    log(f"  執行：雙擊 {PLAYER_NAME}{EXE_SUFFIX}（播放）或 {GUI_NAME}{EXE_SUFFIX}（轉檔）")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except BaseException as exc:
        if isinstance(exc, SystemExit) and exc.code in (0, None):
            raise
        SUMMARY.append(f"錯誤：{exc}")
        publish_summary(ok=False)
        raise
    publish_summary(ok=True)
    sys.exit(code)
