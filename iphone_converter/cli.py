"""命令列介面。不帶任何參數執行時會開啟視窗版。"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import __version__
from .core import (
    QUALITY_CRF,
    RESOLUTIONS,
    SPEED_PRESETS,
    ConversionCancelled,
    ConverterError,
    ConvertOptions,
    FFmpegNotFoundError,
    MediaInfo,
    Plan,
    Progress,
    build_plan,
    command_to_string,
    convert,
    find_tools,
    format_duration,
    format_size,
    plan_jobs,
    probe,
)

EXAMPLES = """範例：
  python -m iphone_converter IMG_0001.MOV
      轉成 H.264 MP4，輸出到 IMG_0001.MOV 旁邊的 converted 資料夾

  python -m iphone_converter D:\\iPhone影片 -o D:\\轉好的影片
      把整個資料夾（含子資料夾）裡的影片轉好，放到指定資料夾

  python -m iphone_converter IMG_0001.MOV -r 1080 -q small
      順便縮成 1080p、檔案更小，適合上傳或傳給別人

  python -m iphone_converter IMG_0001.MOV --mode remux
      不重新編碼，只把 .MOV 換成 .MP4（最快，但影像仍是 HEVC）

  python -m iphone_converter --player IMG_0001.MOV
      用內建播放器直接播放（不用轉檔）

  python -m iphone_converter
      不帶參數：開啟轉檔視窗
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="iphone_converter",
        description="把 iPhone 拍的 HEVC (H.265) / HDR 影片轉成到處都能播放的 H.264 MP4。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXAMPLES,
    )
    p.add_argument("inputs", nargs="*", help="影片檔或資料夾（資料夾會自動找出裡面的 .mov/.mp4/.m4v）")
    p.add_argument("-o", "--output", metavar="資料夾",
                   help="輸出資料夾（預設：每支影片旁邊的 converted 資料夾）")
    p.add_argument("-m", "--mode", choices=["h264", "remux"], default="h264",
                   help="h264＝轉成 H.264（相容性最好，預設）；remux＝只換成 MP4 封裝，不重新編碼")
    p.add_argument("-q", "--quality", choices=list(QUALITY_CRF), default="standard",
                   help="畫質：high＝高畫質 (CRF 18)、standard＝標準 (CRF 20，預設)、small＝省空間 (CRF 23)")
    p.add_argument("--crf", type=int, metavar="0-51",
                   help="自訂 CRF，數字越小畫質越好、檔案越大（會取代 --quality）")
    p.add_argument("--preset", choices=SPEED_PRESETS, default="medium",
                   help="編碼速度，越慢檔案越小（預設 medium）")
    p.add_argument("-r", "--resolution", type=int, choices=RESOLUTIONS, metavar="{" + ",".join(map(str, RESOLUTIONS)) + "}",
                   help="限制解析度（以短邊計算），例如 1080 代表最多 1080p；預設維持原始解析度")
    p.add_argument("-y", "--overwrite", action="store_true", help="輸出檔已存在時直接覆寫（預設會略過）")
    p.add_argument("--no-recursive", action="store_true", help="資料夾只找第一層，不找子資料夾")
    p.add_argument("-n", "--dry-run", action="store_true", help="只列出會怎麼轉、ffmpeg 指令，不實際轉檔")
    p.add_argument("--ffmpeg", metavar="路徑", help="指定 ffmpeg 執行檔（或所在資料夾）")
    p.add_argument("--gui", action="store_true", help="開啟轉檔視窗")
    p.add_argument("--player", action="store_true", help="開啟影片播放器（後面可接要播放的影片）")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


class _ProgressLine:
    """在終端機同一行更新進度條；輸出被導到檔案時不顯示。"""

    def __init__(self) -> None:
        self.enabled = sys.stdout.isatty()
        self.last = 0.0
        self.width = 0

    def update(self, p: Progress) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if now - self.last < 0.25 and p.fraction != 1.0:
            return
        self.last = now
        if p.fraction is not None:
            filled = int(p.fraction * 30)
            text = f"      [{'#' * filled}{'-' * (30 - filled)}] {p.fraction * 100:5.1f}%"
        else:
            text = f"      已處理 {format_duration(p.position)}"
        if p.speed:
            text += f"  {p.speed:.2f}x"
        if p.eta is not None:
            text += f"  剩餘 {format_duration(p.eta)}"
        pad = max(0, self.width - len(text))
        self.width = len(text)
        sys.stdout.write("\r" + text + " " * pad)
        sys.stdout.flush()

    def finish(self) -> None:
        if self.enabled and self.width:
            sys.stdout.write("\r" + " " * (self.width + 4) + "\r")
            sys.stdout.flush()
        self.width = 0


def _setup_console() -> None:
    # Windows 主控台遇到無法顯示的字元時不要整個程式當掉
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def _print_notes(notes: List[str]) -> None:
    for note in notes:
        print(f"      • {note}")


def main(argv: Optional[List[str]] = None) -> int:
    _setup_console()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.player:
        try:
            from .player import main as player_main
        except ImportError as exc:
            print(f"無法開啟播放器（{exc}）。", file=sys.stderr)
            return 2
        return player_main(args.inputs)

    if args.gui or not args.inputs:
        try:
            from .gui import main as gui_main
        except ImportError as exc:
            parser.print_help()
            print(f"\n無法開啟視窗版（{exc}）。請改用命令列，在後面加上影片檔或資料夾。", file=sys.stderr)
            return 2
        return gui_main(args.inputs, ffmpeg=args.ffmpeg)

    if args.crf is not None and not 0 <= args.crf <= 51:
        parser.error("--crf 必須介於 0 到 51")

    try:
        tools = find_tools(args.ffmpeg)
    except FFmpegNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 2

    options = ConvertOptions(
        mode=args.mode,
        crf=args.crf if args.crf is not None else QUALITY_CRF[args.quality],
        preset=args.preset,
        max_resolution=args.resolution,
        overwrite=args.overwrite,
    )
    output_dir = Path(args.output) if args.output else None
    jobs, warnings = plan_jobs(args.inputs, output_dir, recursive=not args.no_recursive)
    for w in warnings:
        print(f"注意：{w}")
    if not jobs:
        print("沒有找到可以轉檔的影片（支援 .mov / .mp4 / .m4v）。", file=sys.stderr)
        return 1

    print(f"共 {len(jobs)} 支影片（ffmpeg：{tools.ffmpeg}）")
    done = skipped = failed = 0
    started = time.monotonic()
    bar = _ProgressLine()

    for i, job in enumerate(jobs, 1):
        print(f"\n[{i}/{len(jobs)}] {job.source}")
        print(f"      → {job.output}")
        try:
            info = probe(job.source, tools)
            print(f"      格式：{info.describe()}")
            if args.dry_run:
                plan = build_plan(info, options, job.output, tools)
                _print_notes(plan.notes)
                if job.output.exists() and not options.overwrite:
                    print("      （輸出檔已存在，實際執行時會略過）")
                print(f"      指令：{command_to_string(plan.args)}")
                continue

            def show_plan(_info: MediaInfo, plan: Plan) -> None:
                _print_notes(plan.notes)

            result = convert(job, options, tools, progress=bar.update, info=info, on_plan=show_plan)
            bar.finish()
            if result.status == "skipped":
                skipped += 1
                print(f"      {result.message}（加上 -y 可以覆寫）")
            else:
                done += 1
                print(f"      完成：{format_size(result.output_size)}，花了 {format_duration(result.elapsed)}")
        except (KeyboardInterrupt, ConversionCancelled):
            bar.finish()
            print("\n已中斷，未完成的檔案已刪除。")
            return 130
        except ConverterError as exc:
            bar.finish()
            failed += 1
            print(f"      失敗：{exc}")

    if not args.dry_run:
        print(
            f"\n全部結束：成功 {done}、略過 {skipped}、失敗 {failed}，"
            f"總共 {format_duration(time.monotonic() - started)}"
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
