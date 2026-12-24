# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 設定：產生三個共用同一份程式庫的執行檔
#   iPhone影片播放器.exe  播放器（直接播放 HEVC / HDR 影片，也能開啟轉檔視窗）
#   iPhone影片轉檔.exe    轉檔視窗
#   iphone-convert.exe    命令列版
# 請用 packaging/build_exe.py 打包，它會順便放入 ffmpeg 並壓成 zip。

import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821  (SPECPATH 由 PyInstaller 提供)
sys.path.insert(0, str(ROOT))
from iphone_converter import __version__  # noqa: E402

APP_DIR_NAME = "iPhoneVideoConverter"
PLAYER_NAME = "iPhone影片播放器"
GUI_NAME = "iPhone影片轉檔"
CLI_NAME = "iphone-convert"
IS_WINDOWS = sys.platform.startswith("win")
ICON = str(ROOT / "iphone_converter" / "assets" / "icon.ico")
WORK_DIR = Path(workpath)  # noqa: F821  (workpath 由 PyInstaller 提供)


def version_file(exe_name, description):
    """產生 Windows「內容 → 詳細資料」裡顯示的版本資訊。"""
    if not IS_WINDOWS:
        return None
    nums = tuple(int(x) for x in (__version__.split(".") + ["0", "0", "0"])[:4])
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040404B0', [
      StringStruct('FileDescription', '{description}'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', '{exe_name}'),
      StringStruct('OriginalFilename', '{exe_name}.exe'),
      StringStruct('ProductName', 'iPhone 影片播放器與轉檔工具'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1028, 1200])])
  ]
)
"""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    path = WORK_DIR / f"version_{exe_name}.txt"
    path.write_text(text, encoding="utf-8")
    return str(path)


def analysis(script):
    return Analysis(  # noqa: F821
        [str(ROOT / "packaging" / script)],
        pathex=[str(ROOT)],
        datas=[(str(ROOT / "iphone_converter" / "assets"), "iphone_converter/assets")],
        excludes=["pytest", "PyInstaller"],
    )


player_a = analysis("player_entry.py")
gui_a = analysis("gui_entry.py")
cli_a = analysis("cli_entry.py")

player_exe = EXE(  # noqa: F821
    PYZ(player_a.pure),  # noqa: F821
    player_a.scripts,
    [],
    exclude_binaries=True,
    name=PLAYER_NAME,
    console=False,
    icon=ICON,
    version=version_file(PLAYER_NAME, "iPhone 影片播放器"),
    upx=False,
)

gui_exe = EXE(  # noqa: F821
    PYZ(gui_a.pure),  # noqa: F821
    gui_a.scripts,
    [],
    exclude_binaries=True,
    name=GUI_NAME,
    console=False,
    icon=ICON,
    version=version_file(GUI_NAME, "iPhone 影片轉檔工具"),
    upx=False,
)
cli_exe = EXE(  # noqa: F821
    PYZ(cli_a.pure),  # noqa: F821
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name=CLI_NAME,
    console=True,
    icon=ICON,
    version=version_file(CLI_NAME, "iPhone 影片轉檔工具（命令列）"),
    upx=False,
)

COLLECT(  # noqa: F821
    player_exe, player_a.binaries, player_a.datas,
    gui_exe, gui_a.binaries, gui_a.datas,
    cli_exe, cli_a.binaries, cli_a.datas,
    name=APP_DIR_NAME,
    upx=False,
)
