"""視窗版（tkinter，Python 內建，不需要另外安裝套件）。

如果有安裝 tkinterdnd2（pip install tkinterdnd2），還可以直接把檔案拖進視窗。
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Dict, List, Optional, Sequence, Tuple

from . import __version__
from .core import (
    DEFAULT_OUTPUT_DIRNAME,
    QUALITY_CRF,
    VIDEO_EXTENSIONS,
    ConversionCancelled,
    ConverterError,
    ConvertOptions,
    FFmpegNotFoundError,
    Job,
    MediaInfo,
    Plan,
    Progress,
    Tools,
    assign_outputs,
    convert,
    expand_inputs,
    find_tools,
    format_duration,
    format_size,
    probe,
)

APP_TITLE = "iPhone 影片轉檔工具"
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
# 自動建置用：設定這個環境變數（值為報告檔路徑）時，視窗開啟後會自我檢查並自動關閉
SMOKE_TEST_ENV = "IPHONE_CONVERTER_SMOKE_TEST"

MODE_CHOICES = [
    ("h264", "轉成 H.264 MP4（建議：任何電腦、手機、電視、網站都能播放）"),
    ("remux", "只換成 MP4 封裝（不重新編碼，最快；但影像仍是 HEVC）"),
]
QUALITY_CHOICES = [
    ("高畫質（檔案較大）", QUALITY_CRF["high"]),
    ("標準（建議）", QUALITY_CRF["standard"]),
    ("省空間（檔案較小）", QUALITY_CRF["small"]),
]
RESOLUTION_CHOICES = [
    ("維持原始解析度", None),
    ("最多 4K (2160p)", 2160),
    ("最多 1440p", 1440),
    ("最多 1080p", 1080),
    ("最多 720p", 720),
    ("最多 480p", 480),
]
SPEED_CHOICES = [
    ("較快", "veryfast"),
    ("標準（建議）", "medium"),
    ("較慢（檔案較小）", "slow"),
]


def _open_in_file_manager(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class App:
    def __init__(self, root: tk.Tk, initial_paths: Sequence[str] = (), ffmpeg: Optional[str] = None,
                 dnd_files: Optional[str] = None) -> None:
        self.root = root
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self.tools: Optional[Tools] = None
        self.worker: Optional[threading.Thread] = None
        self.cancel_event = threading.Event()
        # 清單中每一列：iid → (影片路徑, 來源資料夾)
        self.items: Dict[str, Tuple[Path, Optional[Path]]] = {}
        self.last_output_dir: Optional[Path] = None
        self.current_name = ""
        self.closing = False      # 使用者按了關閉，等背景工作結束後關閉視窗
        self.destroyed = False

        root.title(f"{APP_TITLE} {__version__}")
        root.geometry("980x780")
        root.minsize(820, 640)
        self._build_ui()
        self.dnd_enabled = bool(dnd_files) and self._enable_drag_and_drop(dnd_files)
        self._update_count()

        self._load_tools(ffmpeg)
        if initial_paths:
            self.add_paths(initial_paths)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(100, self._poll_events)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = self.root
        pad = {"padx": 10, "pady": 4, "sticky": "nsew"}
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=3)   # 檔案清單
        root.rowconfigure(5, weight=1)   # 記錄

        header = ttk.Frame(root)
        header.grid(row=0, column=0, **pad)
        ttk.Label(header, text=APP_TITLE, font=("TkDefaultFont", 15, "bold")).pack(anchor="w")
        ttk.Label(
            header,
            text="把 iPhone 拍的 HEVC / HDR 影片（.MOV）轉成到處都能播放的 MP4，"
                 "並保留拍攝日期與位置資訊。",
        ).pack(anchor="w")

        # 檔案清單 -------------------------------------------------------
        list_frame = ttk.LabelFrame(root, text="要轉檔的影片")
        list_frame.grid(row=1, column=0, **pad)

        buttons = ttk.Frame(list_frame)
        buttons.pack(fill="x", padx=6, pady=(6, 2))
        self.btn_add_files = ttk.Button(buttons, text="加入影片…", command=self._choose_files)
        self.btn_add_files.pack(side="left")
        self.btn_add_folder = ttk.Button(buttons, text="加入資料夾…", command=self._choose_folder)
        self.btn_add_folder.pack(side="left", padx=4)
        self.btn_remove = ttk.Button(buttons, text="移除選取", command=self._remove_selected)
        self.btn_remove.pack(side="left")
        self.btn_clear = ttk.Button(buttons, text="清空清單", command=self._clear)
        self.btn_clear.pack(side="left", padx=4)
        self.count_label = ttk.Label(buttons, text="")
        self.count_label.pack(side="right")

        tree_frame = ttk.Frame(list_frame)
        tree_frame.pack(fill="both", expand=True, padx=6, pady=(2, 6))
        self.tree = ttk.Treeview(tree_frame, columns=("info", "status"), height=8, selectmode="extended")
        self.tree.heading("#0", text="檔案")
        self.tree.heading("info", text="影片資訊")
        self.tree.heading("status", text="狀態")
        self.tree.column("#0", width=200, stretch=True)
        self.tree.column("info", width=520, stretch=True)
        self.tree.column("status", width=140, stretch=False)
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Delete>", lambda e: self._remove_selected())
        self.tree.bind("<BackSpace>", lambda e: self._remove_selected())
        self.hint_label = ttk.Label(list_frame, text="", foreground="gray")
        self.hint_label.pack(anchor="w", padx=6, pady=(0, 4))

        # 設定 -----------------------------------------------------------
        opts = ttk.LabelFrame(root, text="轉檔設定")
        opts.grid(row=2, column=0, **pad)
        opts.columnconfigure(1, weight=1)

        ttk.Label(opts, text="轉檔方式：").grid(row=0, column=0, sticky="nw", padx=6, pady=3)
        mode_box = ttk.Frame(opts)
        mode_box.grid(row=0, column=1, columnspan=3, sticky="w")
        self.mode_var = tk.StringVar(value="h264")
        for value, label in MODE_CHOICES:
            ttk.Radiobutton(mode_box, text=label, value=value, variable=self.mode_var,
                            command=self._update_option_states).pack(anchor="w")

        row = ttk.Frame(opts)
        row.grid(row=1, column=0, columnspan=4, sticky="w", padx=6, pady=3)
        ttk.Label(row, text="畫質：").pack(side="left")
        self.quality_var = tk.StringVar(value=QUALITY_CHOICES[1][0])
        self.quality_box = ttk.Combobox(row, textvariable=self.quality_var, state="readonly", width=16,
                                        values=[c[0] for c in QUALITY_CHOICES])
        self.quality_box.pack(side="left", padx=(0, 16))
        ttk.Label(row, text="解析度：").pack(side="left")
        self.res_var = tk.StringVar(value=RESOLUTION_CHOICES[0][0])
        self.res_box = ttk.Combobox(row, textvariable=self.res_var, state="readonly", width=16,
                                    values=[c[0] for c in RESOLUTION_CHOICES])
        self.res_box.pack(side="left", padx=(0, 16))
        ttk.Label(row, text="編碼速度：").pack(side="left")
        self.speed_var = tk.StringVar(value=SPEED_CHOICES[1][0])
        self.speed_box = ttk.Combobox(row, textvariable=self.speed_var, state="readonly", width=16,
                                      values=[c[0] for c in SPEED_CHOICES])
        self.speed_box.pack(side="left")

        ttk.Label(opts, text="輸出位置：").grid(row=2, column=0, sticky="nw", padx=6, pady=3)
        out_box = ttk.Frame(opts)
        out_box.grid(row=2, column=1, columnspan=3, sticky="we", padx=(0, 6))
        out_box.columnconfigure(1, weight=1)
        self.out_mode = tk.StringVar(value="beside")
        ttk.Radiobutton(out_box, text=f"每支影片旁邊的「{DEFAULT_OUTPUT_DIRNAME}」資料夾",
                        value="beside", variable=self.out_mode,
                        command=self._update_option_states).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Radiobutton(out_box, text="指定資料夾：", value="custom", variable=self.out_mode,
                        command=self._update_option_states).grid(row=1, column=0, sticky="w")
        self.out_dir_var = tk.StringVar()
        self.out_entry = ttk.Entry(out_box, textvariable=self.out_dir_var)
        self.out_entry.grid(row=1, column=1, sticky="we", padx=4)
        self.out_browse = ttk.Button(out_box, text="瀏覽…", command=self._choose_output_dir)
        self.out_browse.grid(row=1, column=2)

        self.overwrite_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="輸出檔已存在時覆寫（不勾選則略過已轉好的影片）",
                        variable=self.overwrite_var).grid(row=3, column=0, columnspan=4, sticky="w", padx=6, pady=(2, 6))

        # 進度 -----------------------------------------------------------
        prog = ttk.Frame(root)
        prog.grid(row=3, column=0, **pad)
        self.status_var = tk.StringVar(value="準備就緒")
        ttk.Label(prog, textvariable=self.status_var).pack(anchor="w")
        self.file_bar = ttk.Progressbar(prog, maximum=1000)
        self.file_bar.pack(fill="x", pady=2)
        self.total_var = tk.StringVar(value="")
        ttk.Label(prog, textvariable=self.total_var).pack(anchor="w")
        self.total_bar = ttk.Progressbar(prog, maximum=1000)
        self.total_bar.pack(fill="x", pady=2)

        actions = ttk.Frame(root)
        actions.grid(row=4, column=0, **pad)
        self.btn_start = ttk.Button(actions, text="開始轉檔", command=self.start)
        self.btn_start.pack(side="left")
        self.btn_cancel = ttk.Button(actions, text="取消", command=self.cancel, state="disabled")
        self.btn_cancel.pack(side="left", padx=6)
        self.btn_open = ttk.Button(actions, text="開啟輸出資料夾", command=self._open_output, state="disabled")
        self.btn_open.pack(side="right")

        # 記錄 -----------------------------------------------------------
        self.log_box = ScrolledText(root, height=6, state="disabled", wrap="word")
        self.log_box.grid(row=5, column=0, padx=10, pady=(0, 10), sticky="nsew")

        self._update_option_states()
        self._update_count()

    def _enable_drag_and_drop(self, dnd_files: str) -> bool:
        try:
            for widget in (self.root, self.tree):
                widget.drop_target_register(dnd_files)  # type: ignore[attr-defined]
                widget.dnd_bind("<<Drop>>", self._on_drop)  # type: ignore[attr-defined]
            return True
        except Exception:  # 拖放只是加分功能，失敗也不影響使用
            return False

    def _on_drop(self, event: "tk.Event") -> str:
        paths = self.root.tk.splitlist(event.data)  # type: ignore[attr-defined]
        if self._is_busy():
            self.log("轉檔中，無法加入新的影片。")
        else:
            self.add_paths(paths)
        return "copy"

    # ------------------------------------------------------------- 狀態
    def _is_busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def _update_option_states(self) -> None:
        busy = self._is_busy()
        encode = self.mode_var.get() == "h264" and not busy
        for box in (self.quality_box, self.res_box, self.speed_box):
            box.configure(state="readonly" if encode else "disabled")
        custom = self.out_mode.get() == "custom" and not busy
        self.out_entry.configure(state="normal" if custom else "disabled")
        self.out_browse.configure(state="normal" if custom else "disabled")
        for btn in (self.btn_add_files, self.btn_add_folder, self.btn_remove, self.btn_clear):
            btn.configure(state="disabled" if busy else "normal")
        self.btn_start.configure(state="disabled" if busy or self.tools is None else "normal")
        self.btn_cancel.configure(state="normal" if busy else "disabled")

    def _update_count(self) -> None:
        n = len(self.items)
        self.count_label.configure(text=f"共 {n} 支影片" if n else "")
        dnd = getattr(self, "dnd_enabled", False)
        if n:
            hint = "提示：也可以直接把影片或資料夾拖進這個視窗。" if dnd else ""
        else:
            hint = "按「加入影片…」或「加入資料夾…」開始" + ("，或直接把影片拖進這個視窗。" if dnd else "。")
        self.hint_label.configure(text=hint)

    def log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _load_tools(self, ffmpeg: Optional[str]) -> None:
        try:
            self.tools = find_tools(ffmpeg)
        except FFmpegNotFoundError as exc:
            self.tools = None
            self.status_var.set("找不到 ffmpeg，請先安裝（見下方說明）")
            message = str(exc)
            self.log(message)
            self.root.after(300, lambda: messagebox.showerror(APP_TITLE, message, parent=self.root))
        else:
            self.log(f"使用 ffmpeg：{self.tools.ffmpeg}（版本 {self.tools.version or '未知'}）")
            if not self.tools.can_tonemap:
                self.log("注意：這個 ffmpeg 沒有 zscale 濾鏡，HDR 影片的顏色轉換會比較不準確。")
        self._update_option_states()

    # ------------------------------------------------------------ 檔案清單
    def _choose_files(self) -> None:
        patterns = " ".join(f"*{ext} *{ext.upper()}" for ext in VIDEO_EXTENSIONS)
        files = filedialog.askopenfilenames(
            parent=self.root, title="選擇 iPhone 影片",
            filetypes=[("影片檔", patterns), ("所有檔案", "*.*")],
        )
        if files:
            self.add_paths(files)

    def _choose_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self.root, title="選擇有影片的資料夾（含子資料夾）")
        if folder:
            self.add_paths([folder])

    def _choose_output_dir(self) -> None:
        folder = filedialog.askdirectory(parent=self.root, title="選擇輸出資料夾")
        if folder:
            self.out_dir_var.set(folder)

    def add_paths(self, paths: Sequence[str]) -> None:
        entries, warnings = expand_inputs(paths, recursive=True)
        for w in warnings:
            self.log(w)
        existing = {os.path.normcase(str(p)) for p, _ in self.items.values()}
        new: List[Tuple[str, Path]] = []
        for path, base in entries:
            if os.path.normcase(str(path)) in existing:
                continue
            iid = self.tree.insert("", "end", text=path.name, values=("讀取中…", "等待中"))
            self.items[iid] = (path, base)
            new.append((iid, path))
        if new:
            self.log(f"加入 {len(new)} 支影片")
            threading.Thread(target=self._probe_worker, args=(new,), daemon=True).start()
        elif entries:
            self.log("這些影片已經在清單裡了")
        self._update_count()

    def _probe_worker(self, items: List[Tuple[str, Path]]) -> None:
        if self.tools is None:
            for iid, _ in items:
                self.events.put(("info", iid, "（需要 ffmpeg 才能讀取）"))
            return
        for iid, path in items:
            try:
                text = probe(path, self.tools).describe()
            except ConverterError as exc:
                text = f"無法讀取：{exc}"
            self.events.put(("info", iid, text))

    def _remove_selected(self) -> None:
        if self._is_busy():
            return
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self.items.pop(iid, None)
        self._update_count()

    def _clear(self) -> None:
        if self._is_busy():
            return
        self.tree.delete(*self.tree.get_children())
        self.items.clear()
        self._update_count()

    def _set_status(self, iid: str, text: str) -> None:
        if self.tree.exists(iid):
            self.tree.set(iid, "status", text)

    # ------------------------------------------------------------ 轉檔
    def _collect_options(self) -> ConvertOptions:
        quality = dict(QUALITY_CHOICES)[self.quality_var.get()]
        resolution = dict(RESOLUTION_CHOICES)[self.res_var.get()]
        speed = dict(SPEED_CHOICES)[self.speed_var.get()]
        return ConvertOptions(
            mode=self.mode_var.get(),
            crf=quality,
            preset=speed,
            max_resolution=resolution,
            overwrite=self.overwrite_var.get(),
        )

    def start(self) -> None:
        if self._is_busy() or self.tools is None:
            return
        iids = list(self.tree.get_children())
        if not iids:
            messagebox.showinfo(APP_TITLE, "請先加入要轉檔的影片。", parent=self.root)
            return
        output_dir: Optional[Path] = None
        if self.out_mode.get() == "custom":
            text = self.out_dir_var.get().strip()
            if not text:
                messagebox.showwarning(APP_TITLE, "請選擇輸出資料夾。", parent=self.root)
                return
            output_dir = Path(text)
            try:
                output_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror(APP_TITLE, f"無法建立輸出資料夾：{exc}", parent=self.root)
                return

        options = self._collect_options()
        jobs = assign_outputs([self.items[iid] for iid in iids], output_dir)
        work = list(zip(iids, jobs))
        for iid in iids:
            self._set_status(iid, "等待中")
        self.last_output_dir = output_dir or jobs[0].output.parent
        self.cancel_event.clear()
        self.file_bar["value"] = 0
        self.total_bar["value"] = 0
        self.log(f"開始轉檔，共 {len(work)} 支影片")
        self.worker = threading.Thread(target=self._work, args=(work, options, self.tools), daemon=True)
        self.worker.start()
        self._update_option_states()

    def cancel(self) -> None:
        if self._is_busy():
            self.cancel_event.set()
            self.status_var.set("正在取消…")
            self.btn_cancel.configure(state="disabled")

    def _work(self, work: List[Tuple[str, Job]], options: ConvertOptions, tools: Tools) -> None:
        post = self.events.put
        done = skipped = failed = 0
        total = len(work)
        for index, (iid, job) in enumerate(work):
            if self.cancel_event.is_set():
                break
            post(("start", iid, index, total, job))

            def on_plan(info: MediaInfo, plan: Plan, iid: str = iid) -> None:
                post(("plan", iid, info, plan))

            def on_progress(p: Progress, index: int = index) -> None:
                post(("progress", index, total, p))

            try:
                result = convert(job, options, tools, progress=on_progress,
                                 cancel_event=self.cancel_event, on_plan=on_plan)
            except ConversionCancelled:
                post(("status", iid, "已取消"))
                break
            except ConverterError as exc:
                failed += 1
                post(("failed", iid, job, str(exc)))
                continue
            except Exception as exc:  # 意料之外的錯誤也不要讓整個程式卡住
                failed += 1
                post(("failed", iid, job, f"{type(exc).__name__}: {exc}"))
                continue
            if result.status == "skipped":
                skipped += 1
                post(("skipped", iid, job))
            else:
                done += 1
                post(("done", iid, result))
        post(("finished", done, skipped, failed, self.cancel_event.is_set()))

    # -------------------------------------------------------- 事件處理
    def _poll_events(self) -> None:
        try:
            while True:
                self._handle_event(self.events.get_nowait())
                if self.destroyed:
                    return
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "info":
            _, iid, text = event
            if self.tree.exists(iid):
                self.tree.set(iid, "info", text)
        elif kind == "start":
            _, iid, index, total, job = event
            self._set_status(iid, "轉檔中…")
            self.tree.see(iid)
            self.current_name = job.source.name
            self.status_var.set(f"正在轉檔：{self.current_name}")
            self.total_var.set(f"整體進度：第 {index + 1} / {total} 支")
            self.file_bar["value"] = 0
            self.total_bar["value"] = 1000 * index / total
            self.log(f"[{index + 1}/{total}] {job.source.name} → {job.output}")
        elif kind == "plan":
            _, iid, info, plan = event
            if self.tree.exists(iid):
                self.tree.set(iid, "info", info.describe())
            for note in plan.notes:
                self.log(f"    • {note}")
        elif kind == "progress":
            _, index, total, p = event
            if p.fraction is not None:
                self.file_bar["value"] = 1000 * p.fraction
                self.total_bar["value"] = 1000 * (index + p.fraction) / total
                text = f"{p.fraction * 100:.0f}%"
            else:
                text = f"已處理 {format_duration(p.position)}"
            if p.speed:
                text += f"　速度 {p.speed:.1f}x"
            if p.eta is not None:
                text += f"　剩餘約 {format_duration(p.eta)}"
            self.status_var.set(f"正在轉檔：{self.current_name}（{text}）")
        elif kind == "status":
            _, iid, text = event
            self._set_status(iid, text)
        elif kind == "done":
            _, iid, result = event
            self._set_status(iid, f"完成 {format_size(result.output_size)}")
            self.file_bar["value"] = 1000
            self.log(f"    完成：{format_size(result.output_size)}，花了 {format_duration(result.elapsed)}")
        elif kind == "skipped":
            _, iid, job = event
            self._set_status(iid, "已存在，略過")
            self.log("    輸出檔已存在，略過（勾選「覆寫」可重新轉檔）")
        elif kind == "failed":
            _, iid, job, message = event
            self._set_status(iid, "失敗")
            self.log(f"    失敗：{message}")
        elif kind == "finished":
            _, done, skipped, failed, cancelled = event
            self.worker = None
            self._update_option_states()
            if self.closing:
                self._destroy()
                return
            summary = f"成功 {done}、略過 {skipped}、失敗 {failed}"
            if cancelled:
                self.status_var.set(f"已取消（{summary}）")
                self.log(f"已取消。{summary}")
            else:
                self.status_var.set(f"全部完成！{summary}")
                self.total_bar["value"] = 1000
                self.log(f"全部完成！{summary}")
            if done:
                self.btn_open.configure(state="normal")
            if not cancelled and failed:
                messagebox.showwarning(APP_TITLE, f"轉檔結束：{summary}\n失敗原因請看下方記錄。", parent=self.root)

    def _open_output(self) -> None:
        if self.last_output_dir and self.last_output_dir.exists():
            try:
                _open_in_file_manager(self.last_output_dir)
            except OSError as exc:
                messagebox.showerror(APP_TITLE, f"無法開啟資料夾：{exc}", parent=self.root)

    def _on_close(self) -> None:
        if self._is_busy():
            if not messagebox.askyesno(APP_TITLE, "還在轉檔中，確定要取消並離開嗎？", parent=self.root):
                return
            self.closing = True
            self.cancel_event.set()
            self.status_var.set("正在取消並關閉…")
            # 等背景工作把 ffmpeg 停掉、刪除未完成的檔案後（收到 finished 事件）再關閉
            return
        self._destroy()

    def _destroy(self) -> None:
        self.destroyed = True
        self.root.destroy()


def _make_root() -> Tuple[tk.Tk, Optional[str]]:
    """有安裝 tkinterdnd2 就啟用拖放，沒有就用一般視窗。"""
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore[import-not-found]

        return TkinterDnD.Tk(), DND_FILES
    except Exception:
        return tk.Tk(), None


def main(paths: Sequence[str] = (), ffmpeg: Optional[str] = None) -> int:
    if sys.platform.startswith("win"):
        try:  # 高解析度螢幕上字才不會糊
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:
            pass
    root, dnd_files = _make_root()
    setup_style(root)
    set_window_icon(root)
    app = App(root, paths, ffmpeg=ffmpeg, dnd_files=dnd_files)
    report = os.environ.get(SMOKE_TEST_ENV)
    if report:
        root.after(3000, lambda: _finish_smoke_test(app, Path(report)))
    root.mainloop()
    return 0


def set_window_icon(root: tk.Tk) -> None:
    try:
        ico, png = ASSETS_DIR / "icon.ico", ASSETS_DIR / "icon.png"
        if sys.platform.startswith("win") and ico.exists():
            root.iconbitmap(default=str(ico))
        elif png.exists():
            image = tk.PhotoImage(file=str(png))
            root.iconphoto(True, image)
            root._app_icon = image  # type: ignore[attr-defined]  # 保留參照，避免圖示被回收
    except tk.TclError:
        pass


def _finish_smoke_test(app: App, report: Path) -> None:
    """寫出自我檢查結果（視窗能開、找得到 ffmpeg、能讀影片資訊），然後關閉視窗。"""
    tools = app.tools
    lines = [
        f"version={__version__}",
        f"ffmpeg={tools.ffmpeg if tools else ''}",
        f"can_tonemap={bool(tools and tools.can_tonemap)}",
        f"drag_and_drop={app.dnd_enabled}",
        f"items={len(app.items)}",
    ]
    lines += [f"info={app.tree.set(iid, 'info')}" for iid in app.tree.get_children()]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    app._destroy()


def setup_style(root: tk.Tk) -> None:
    style = ttk.Style(root)
    if sys.platform.startswith("linux") and "clam" in style.theme_names():
        style.theme_use("clam")
        # clam 預設的進度條顏色和背景幾乎一樣，改成看得清楚的藍色
        style.configure("Horizontal.TProgressbar", background="#2f7de1",
                        lightcolor="#5b9cf0", darkcolor="#1f63c0", bordercolor="#1f63c0")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
