"""iPhone 影片播放器：用 mpv 播放 HEVC (H.265) / HDR 影片，不需要轉檔。

播放核心是 libmpv（透過 Python 套件 python-mpv），它支援 HEVC、杜比視界 / HLG HDR
（自動轉成一般螢幕看得正常的顏色）、直拍影片自動轉正，以及顯示卡硬體解碼。
介面用 tkinter，另外可以一鍵開啟轉檔視窗，把影片轉成 H.264 MP4。
"""

from __future__ import annotations

import os
import queue
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import __version__
from .core import VIDEO_EXTENSIONS, _app_dir, expand_inputs, format_duration
from .gui import SMOKE_TEST_ENV, App as ConverterApp, _make_root, set_window_icon, setup_style

PLAYER_TITLE = "iPhone 影片播放器"
# 播放器除了 iPhone 的 .mov / .mp4 之外，也能播放常見的影片格式
PLAYABLE_EXTENSIONS = VIDEO_EXTENSIONS + (
    ".mkv", ".webm", ".avi", ".wmv", ".flv", ".3gp", ".mts", ".m2ts", ".ts", ".mpg", ".mpeg",
)
SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
# 只列出能嵌入視窗的輸出方式（例如 sdl 會另外開一個視窗）
VIDEO_OUTPUTS = "gpu-next,gpu,direct3d" if os.name == "nt" else "gpu-next,gpu,xv,x11"
# Linux：只用 X11 的繪圖環境。mpv 探測 DRM（/dev/dri）失敗時會誤關檔案代碼 0，
# 如果那剛好是 mpv 自己的 X 連線，整個程式會被關掉；嵌入視窗本來也用不到 DRM。
GPU_CONTEXTS = None if os.name == "nt" else "x11egl"
# 疑難排解用：設定環境變數 IPHONE_PLAYER_VO（例如 x11 或 direct3d）可指定其他畫面輸出方式
VO_OVERRIDE_ENV = "IPHONE_PLAYER_VO"
LIBMPV_NAMES = ("libmpv-2.dll", "mpv-2.dll", "mpv-1.dll")

# mpv 的 end-file 原因
END_EOF, END_ERROR = 0, 4

# 深色配色
BG = "#17181a"
BAR = "#222326"
HOVER = "#34363b"
FG = "#e8eaed"
DIM = "#9aa0a6"
ACCENT = "#3b8cff"
TROUGH = "#4a4d52"
LIST_BG = "#1d1e21"
LIST_SEL = "#2d4f86"
PLAYING_FG = "#7fb6ff"

MPV_MISSING_HELP = """找不到播放核心 libmpv，無法播放影片。
  • Windows：請使用打包好的 exe 版本（已內建播放核心），
             或把 libmpv-2.dll 放到本程式資料夾裡的 mpv\\ 資料夾
  • macOS：  brew install mpv
  • Linux：  sudo apt install libmpv2
另外也需要 Python 套件：pip install mpv"""


class PlayerUnavailable(Exception):
    pass


def load_mpv_module() -> Any:
    """載入 python-mpv。Windows 上先把內建的 libmpv-2.dll 所在資料夾加入搜尋路徑。"""
    if os.name == "nt":
        app = _app_dir()
        dirs = [Path(os.environ["MPV_DLL_DIR"])] if os.environ.get("MPV_DLL_DIR") else []
        dirs += [app / "mpv", app]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(Path(meipass))
        for d in dirs:
            if any((d / name).is_file() for name in LIBMPV_NAMES):
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(str(d))
                except (AttributeError, OSError):
                    pass
                break
    try:
        import mpv  # type: ignore[import-not-found]
    except (ImportError, OSError) as exc:
        raise PlayerUnavailable(f"{MPV_MISSING_HELP}\n\n（詳細：{exc}）")
    return mpv


def describe_video(video_format: Optional[str], params: Optional[Dict[str, Any]],
                   fps: Optional[float], hwdec: Optional[str]) -> str:
    """把 mpv 的影片資訊整理成一行文字，例如「HEVC (H.265)，3840×2160，60fps，HDR (HLG)，硬體解碼」。"""
    if not params:
        return ""
    codec = {"hevc": "HEVC (H.265)", "h264": "H.264", "av1": "AV1", "vp9": "VP9"}.get(
        (video_format or "").lower(), (video_format or "?").upper())
    w, h = params.get("dw") or params.get("w") or 0, params.get("dh") or params.get("h") or 0
    if int(params.get("rotate") or 0) % 180 == 90:
        w, h = h, w
    parts = [codec, f"{w}×{h}"]
    if fps:
        parts.append(f"{fps:.0f}fps")
    hdr = {"hlg": "HDR (HLG)", "pq": "HDR (PQ)"}.get(str(params.get("gamma") or ""))
    if hdr:
        parts.append(hdr)
    if h > w:
        parts.append("直式")
    if hwdec:
        parts.append("軟體解碼" if hwdec == "no" else "硬體解碼")
    return "，".join(parts)


def speed_label(speed: float) -> str:
    return f"{speed:g}x"


# --------------------------------------------------------------------------
# 自製的深色小元件（tk.Button 在 macOS 不能改顏色，所以用 Label 做按鈕）
# --------------------------------------------------------------------------

class FlatButton(tk.Label):
    def __init__(self, master: tk.Misc, text: str, command: Callable[[], None], **kw: Any) -> None:
        kw.setdefault("bg", BAR)
        super().__init__(master, text=text, fg=FG, padx=12, pady=5, cursor="hand2", **kw)
        self._bg = kw["bg"]
        self.command = command
        self.enabled = True
        self.bind("<Enter>", lambda e: self.enabled and self.configure(bg=HOVER))
        self.bind("<Leave>", lambda e: self.configure(bg=self._bg))
        self.bind("<ButtonRelease-1>", self._click)

    def _click(self, event: "tk.Event") -> None:
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        if self.enabled and inside:
            self.command()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(fg=FG if enabled else "#5f6368", cursor="hand2" if enabled else "arrow")


class Slider(tk.Canvas):
    """可以點、可以拖的橫向滑桿（進度條和音量共用）。值是 0.0 ~ 1.0。"""

    def __init__(self, master: tk.Misc, on_drag: Callable[[float], None],
                 on_release: Callable[[float], None], height: int = 18, **kw: Any) -> None:
        super().__init__(master, height=height, bg=kw.pop("bg", BAR), highlightthickness=0,
                         cursor="hand2", **kw)
        self.value = 0.0
        self.dragging = False
        self.enabled = True
        self.on_drag, self.on_release = on_drag, on_release
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)

    def _fraction(self, x: int) -> float:
        pad = 7
        width = max(1, self.winfo_width() - 2 * pad)
        return min(1.0, max(0.0, (x - pad) / width))

    def _press(self, event: "tk.Event") -> None:
        if not self.enabled:
            return
        self.dragging = True
        self.value = self._fraction(event.x)
        self._draw()
        self.on_drag(self.value)

    def _move(self, event: "tk.Event") -> None:
        if self.dragging:
            self.value = self._fraction(event.x)
            self._draw()
            self.on_drag(self.value)

    def _release(self, event: "tk.Event") -> None:
        if self.dragging:
            self.dragging = False
            self.value = self._fraction(event.x)
            self._draw()
            self.on_release(self.value)

    def set(self, value: float) -> None:
        if not self.dragging and abs(value - self.value) > 1e-4:
            self.value = min(1.0, max(0.0, value))
            self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        pad, mid = 7, h // 2
        x = pad + (w - 2 * pad) * self.value
        self.create_line(pad, mid, w - pad, mid, fill=TROUGH, width=4, capstyle="round")
        if self.enabled:
            self.create_line(pad, mid, x, mid, fill=ACCENT, width=4, capstyle="round")
            self.create_oval(x - 6, mid - 6, x + 6, mid + 6, fill="white", outline="")


# --------------------------------------------------------------------------
# 播放器主視窗
# --------------------------------------------------------------------------

class PlayerApp:
    def __init__(self, root: tk.Tk, paths: Sequence[str] = (), dnd_files: Optional[str] = None) -> None:
        self.root = root
        self.dnd_files = dnd_files
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self.playlist: List[Path] = []
        self.current: Optional[int] = None
        self.player: Any = None
        self.player_error = ""
        self.last_error = ""
        self.fullscreen = False
        self.show_playlist = True
        self.pending_advance = False
        self.info_text = ""
        self.converter: Optional[ConverterApp] = None
        self.closing = False
        self._marked: Optional[int] = None      # 清單裡目前標示為「播放中」的那一列
        self.loaded = False                     # 目前這部影片是否已成功開啟
        self.no_audio_device = False
        self._placeholder_state: Optional[str] = None

        root.title(PLAYER_TITLE)
        root.geometry("1120x720")
        root.minsize(760, 480)
        root.configure(bg=BG)
        family = "Microsoft JhengHei UI" if "Microsoft JhengHei UI" in tkfont.families(root) else \
            tkfont.nametofont("TkDefaultFont").actual()["family"]
        self.font = (family, 10)
        self.small_font = (family, 9)
        self._build_ui()
        self._start_mpv()
        self._bind_keys()
        if dnd_files:
            self._enable_drag_and_drop(dnd_files)
        self._update_placeholder()
        if paths:
            self.add_paths(paths, play=True)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._tick)

    # ---------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        # 上方工具列
        self.toolbar = tk.Frame(root, bg=BAR)
        self.toolbar.grid(row=0, column=0, sticky="ew")
        for text, cmd in (("開啟影片", self.choose_files), ("開啟資料夾", self.choose_folder),
                          ("轉成 MP4…", self.open_converter)):
            FlatButton(self.toolbar, text, cmd, font=self.font).pack(side="left", padx=(4, 0), pady=4)
        self.btn_playlist = FlatButton(self.toolbar, "隱藏清單", self.toggle_playlist, font=self.font)
        self.btn_playlist.pack(side="right", padx=4, pady=4)

        # 中間：影片 + 播放清單
        self.main = tk.Frame(root, bg=BG)
        self.main.grid(row=1, column=0, sticky="nsew")
        self.main.rowconfigure(0, weight=1)
        self.main.columnconfigure(0, weight=1)
        self.video = tk.Frame(self.main, bg="black", takefocus=1)
        self.video.grid(row=0, column=0, sticky="nsew")
        self.placeholder = tk.Label(self.video, bg="black", fg=DIM, font=(self.font[0], 13), justify="center")

        self.playlist_frame = tk.Frame(self.main, bg=LIST_BG, width=280)
        self.playlist_frame.grid(row=0, column=1, sticky="ns")
        self.playlist_frame.grid_propagate(False)
        self.playlist_frame.rowconfigure(1, weight=1)
        self.playlist_frame.columnconfigure(0, weight=1)
        self.playlist_title = tk.Label(self.playlist_frame, text="播放清單", bg=LIST_BG, fg=FG,
                                       font=self.font, anchor="w", padx=10, pady=6)
        self.playlist_title.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.listbox = tk.Listbox(
            self.playlist_frame, bg=LIST_BG, fg=FG, selectbackground=LIST_SEL, selectforeground="white",
            highlightthickness=0, bd=0, activestyle="none", font=self.font, selectmode="extended",
        )
        self.listbox.grid(row=1, column=0, sticky="nsew", padx=(6, 0))
        scroll = tk.Scrollbar(self.playlist_frame, command=self.listbox.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.bind("<Double-Button-1>", lambda e: self._play_selected())
        self.listbox.bind("<Return>", lambda e: self._play_selected())
        self.listbox.bind("<Delete>", lambda e: self.remove_selected())
        list_buttons = tk.Frame(self.playlist_frame, bg=LIST_BG)
        list_buttons.grid(row=2, column=0, columnspan=2, sticky="ew")
        FlatButton(list_buttons, "移除選取", self.remove_selected, bg=LIST_BG, font=self.small_font).pack(side="left")
        FlatButton(list_buttons, "清空", self.clear_playlist, bg=LIST_BG, font=self.small_font).pack(side="left")

        # 進度列
        self.seek_row = tk.Frame(root, bg=BAR)
        self.seek_row.grid(row=2, column=0, sticky="ew")
        self.seek_row.columnconfigure(1, weight=1)
        self.time_label = tk.Label(self.seek_row, text="0:00", bg=BAR, fg=FG, font=self.small_font, width=8)
        self.time_label.grid(row=0, column=0, padx=(6, 0), pady=(6, 0))
        self.seekbar = Slider(self.seek_row, self._on_seek_drag, self._on_seek_release)
        self.seekbar.grid(row=0, column=1, sticky="ew", pady=(6, 0))
        self.duration_label = tk.Label(self.seek_row, text="0:00", bg=BAR, fg=FG, font=self.small_font, width=8)
        self.duration_label.grid(row=0, column=2, padx=(0, 6), pady=(6, 0))

        # 控制列
        self.controls = tk.Frame(root, bg=BAR)
        self.controls.grid(row=3, column=0, sticky="ew")
        self.btn_prev = FlatButton(self.controls, "◀◀ 上一部", self.previous, font=self.font)
        self.btn_prev.pack(side="left", padx=(6, 0), pady=4)
        self.btn_play = FlatButton(self.controls, "▶ 播放", self.toggle_pause, font=(self.font[0], 11, "bold"))
        self.btn_play.configure(width=8)
        self.btn_play.pack(side="left", padx=2, pady=4)
        self.btn_next = FlatButton(self.controls, "下一部 ▶▶", self.next, font=self.font)
        self.btn_next.pack(side="left", pady=4)

        self.btn_full = FlatButton(self.controls, "全螢幕", lambda: self.set_fullscreen(True), font=self.font)
        self.btn_full.pack(side="right", padx=(0, 6), pady=4)
        self.speed_button = tk.Menubutton(self.controls, text="速度 1x", bg=BAR, fg=FG, activebackground=HOVER,
                                          activeforeground=FG, relief="flat", bd=0, padx=10, pady=5,
                                          font=self.font, cursor="hand2", highlightthickness=0)
        speed_menu = tk.Menu(self.speed_button, tearoff=False)
        for speed in SPEEDS:
            speed_menu.add_command(label=speed_label(speed), command=lambda s=speed: self.set_speed(s))
        self.speed_button.configure(menu=speed_menu)
        self.speed_button.pack(side="right", padx=4, pady=4)
        self.volume = Slider(self.controls, self._on_volume, self._on_volume, width=110)
        self.volume.pack(side="right", padx=(0, 8))
        self.volume.set(0.8)
        self.btn_mute = FlatButton(self.controls, "音量", self.toggle_mute, font=self.font)
        self.btn_mute.configure(width=6)
        self.btn_mute.pack(side="right")

        # 狀態列
        self.status = tk.Label(root, text="", bg=BG, fg=DIM, font=self.small_font, anchor="w", padx=10, pady=3)
        self.status.grid(row=4, column=0, sticky="ew")

        self._chrome = [self.toolbar, self.seek_row, self.controls, self.status]

    def _enable_drag_and_drop(self, dnd_files: str) -> None:
        try:
            for widget in (self.root, self.video, self.listbox, self.placeholder):
                widget.drop_target_register(dnd_files)  # type: ignore[attr-defined]
                widget.dnd_bind("<<Drop>>", self._on_drop)  # type: ignore[attr-defined]
        except Exception:
            self.dnd_files = None

    def _on_drop(self, event: "tk.Event") -> str:
        self.add_paths(self.root.tk.splitlist(event.data), play=True)  # type: ignore[attr-defined]
        return "copy"

    def _update_placeholder(self) -> None:
        playing = self.player is not None and self.current is not None and not self._idle()
        state = "playing" if playing else ("error" if self.player is None else "idle")
        if state == self._placeholder_state:
            return
        self._placeholder_state = state
        if playing:
            self.placeholder.place_forget()
            return
        if self.player is None:
            text = self.player_error or "播放核心載入中…"
        else:
            text = "把 iPhone 影片拖到這裡播放\n或按左上角「開啟影片」" if self.dnd_files else \
                "按左上角「開啟影片」或「開啟資料夾」開始播放"
            text += "\n\n支援 HEVC (H.265)、杜比視界 / HDR、直拍影片"
        self.placeholder.configure(text=text)
        self.placeholder.place(relx=0.5, rely=0.5, anchor="center")

    # ---------------------------------------------------------------- mpv
    def _start_mpv(self) -> None:
        try:
            mpv = load_mpv_module()
            self.video.update_idletasks()
            self.player = mpv.MPV(
                wid=str(self.video.winfo_id()),
                vo=os.environ.get(VO_OVERRIDE_ENV) or VIDEO_OUTPUTS,  # 用顯示卡繪製，不行就退回較簡單的方式
                hwdec="auto-safe",           # 能用顯示卡解碼就用，比較省電、4K 也順
                # HDR → 一般螢幕：用影片標示的亮度做色調映射。逐格偵測亮度（hdr-compute-peak）
                # 在部分顯示環境會讓 iPhone 的 HLG 影片整體偏暗，所以關掉，亮度和原貌較一致。
                hdr_compute_peak="no",
                idle="yes",
                keep_open="no",
                osc=True,                    # mpv 內建的螢幕控制列，只在全螢幕時顯示
                script_opts="osc-visibility=never,osc-idlescreen=no",
                input_default_bindings=False,
                input_vo_keyboard=False,     # 鍵盤交給視窗處理（快捷鍵統一由這裡定義）
                ytdl=False,
                **({"gpu_context": GPU_CONTEXTS} if GPU_CONTEXTS else {}),
                log_handler=self._on_mpv_log,
                loglevel="error",
            )
            self.mpv_version = str(self.player.mpv_version)
        except PlayerUnavailable as exc:
            self.player = None
            self.player_error = str(exc)
            self.status.configure(text="找不到播放核心 libmpv")
            self.root.after(300, lambda: messagebox.showerror(PLAYER_TITLE, self.player_error, parent=self.root))
            return
        except Exception as exc:
            self.player = None
            self.player_error = f"播放核心啟動失敗：{exc}"
            self.status.configure(text=self.player_error)
            return

        try:  # mpv 自己的拖放會繞過播放清單，交給本程式處理
            self.player["drag-and-drop"] = "no"
        except Exception:
            pass
        post = self.events.put
        self.player.register_event_callback(self._on_mpv_event)
        # mpv 內建控制列（全螢幕時才顯示）的全螢幕按鈕會切換 mpv 的 fullscreen 屬性；
        # 本程式從不寫入這個屬性，所以它每變一次就代表使用者按了那個按鈕
        last = {"value": None}

        def on_fullscreen(name: str, value: Any) -> None:
            if last["value"] is not None and value != last["value"]:
                post(("toggle_fullscreen",))
            last["value"] = value

        self.player.observe_property("fullscreen", on_fullscreen)
        # 影片畫面上的滑鼠：單擊暫停 / 播放，雙擊全螢幕，滾輪調音量
        bindings = {
            "MBTN_LEFT": ("click",), "MBTN_LEFT_DBL": ("toggle_fullscreen",),
            "WHEEL_UP": ("volume", 5), "WHEEL_DOWN": ("volume", -5),
        }
        for key, action in bindings.items():
            self.player.register_key_binding(
                key, lambda state, *_, action=action: state[:1] in ("d", "p") and post(action))
        self.player.volume = 80

    def _on_mpv_event(self, event: Any) -> None:  # 在 mpv 的執行緒裡被呼叫，只能放進佇列
        try:
            name = str(event.event_id)
            if "end-file" in name:
                self.events.put(("end-file", getattr(getattr(event, "data", None), "reason", None)))
            elif "file-loaded" in name:
                self.events.put(("file-loaded",))
        except Exception:
            pass

    def _on_mpv_log(self, level: str, component: str, message: str) -> None:
        self.events.put(("log", f"{component}: {message.strip()}"))

    def _idle(self) -> bool:
        try:
            return bool(self.player.idle_active)
        except Exception:
            return True

    def _prop(self, name: str) -> Any:
        try:
            return getattr(self.player, name)
        except Exception:
            return None

    # ---------------------------------------------------------- 播放清單
    def add_paths(self, paths: Sequence[str], play: bool = False) -> None:
        entries, warnings = expand_inputs(paths, recursive=True, extensions=PLAYABLE_EXTENSIONS)
        existing = {os.path.normcase(str(p)) for p in self.playlist}
        first_new: Optional[int] = None
        for path, _ in entries:
            key = os.path.normcase(str(path))
            if key in existing:
                if first_new is None:  # 已經在清單裡：直接播放那一部
                    first_new = next(i for i, p in enumerate(self.playlist) if os.path.normcase(str(p)) == key)
                continue
            existing.add(key)
            self.playlist.append(path)
            self.listbox.insert("end", "")
            self._render_item(len(self.playlist) - 1)
            if first_new is None:
                first_new = len(self.playlist) - 1
        self._refresh_playlist_title()
        if warnings and not entries:
            self.status.configure(text=warnings[0])
        if play and first_new is not None:
            self.play_index(first_new)

    def _render_item(self, i: int) -> None:
        playing = i == self.current
        selected = self.listbox.selection_includes(i)
        self.listbox.delete(i)
        self.listbox.insert(i, f"▶ {self.playlist[i].name}" if playing else f"    {self.playlist[i].name}")
        self.listbox.itemconfigure(i, fg=PLAYING_FG if playing else FG)
        if selected:
            self.listbox.selection_set(i)

    def _refresh_playlist_title(self, rebuild: bool = False) -> None:
        n = len(self.playlist)
        self.playlist_title.configure(text=f"播放清單（{n}）" if n else "播放清單")
        rows = range(n) if rebuild else {self._marked, self.current} - {None}
        for i in rows:
            if i is not None and 0 <= i < n:
                self._render_item(i)
        self._marked = self.current

    def _play_selected(self) -> None:
        sel = self.listbox.curselection()
        if sel:
            self.play_index(sel[0])
            self.video.focus_set()

    def remove_selected(self) -> None:
        for i in sorted(self.listbox.curselection(), reverse=True):
            if i == self.current:
                self.stop()
            self.playlist.pop(i)
            self.listbox.delete(i)
            if self.current is not None and i < self.current:
                self.current -= 1
        self._refresh_playlist_title(rebuild=True)

    def clear_playlist(self) -> None:
        self.stop()
        self.playlist.clear()
        self.listbox.delete(0, "end")
        self._refresh_playlist_title(rebuild=True)

    # ---------------------------------------------------------- 播放控制
    def play_index(self, index: int) -> None:
        if self.player is None or not 0 <= index < len(self.playlist):
            return
        self.current = index
        self.pending_advance = False
        self.loaded = False
        self.last_error = ""
        self.info_text = ""
        path = self.playlist[index]
        self.player.loadfile(str(path))
        self.player.pause = False
        self.root.title(f"{path.name} - {PLAYER_TITLE}")
        self.status.configure(text=f"載入中：{path.name}")
        self.listbox.selection_clear(0, "end")
        self.listbox.see(index)
        self._refresh_playlist_title()
        self.placeholder.place_forget()

    def stop(self) -> None:
        if self.player is not None:
            self.player.command("stop")
        self.current = None
        self.pending_advance = False
        self.root.title(PLAYER_TITLE)
        self._refresh_playlist_title()
        self._update_placeholder()

    def toggle_pause(self) -> None:
        if self.player is None:
            return
        if self.current is None or self._idle():
            if self.playlist:  # 沒有在播：從選取的或第一部開始
                sel = self.listbox.curselection()
                self.play_index(sel[0] if sel else (self.current or 0))
            else:
                self.choose_files()
            return
        self.player.pause = not self.player.pause

    def next(self) -> None:
        if self.current is not None and self.current + 1 < len(self.playlist):
            self.play_index(self.current + 1)

    def _run(self, action: Callable[[], Any]) -> None:
        """執行 mpv 指令；影片還在載入等情況下指令會失敗，忽略即可。"""
        if self.player is None or self._idle():
            return
        try:
            action()
        except Exception:
            pass

    def previous(self) -> None:
        if self.current is None or self.player is None:
            return
        at_start = (self._prop("time_pos") or 0) <= 3
        if self.current > 0 and (at_start or self._idle()):
            self.play_index(self.current - 1)
        else:  # 播超過 3 秒先回到開頭，跟一般播放器一樣
            self._run(lambda: self.player.seek(0, "absolute"))

    def seek_relative(self, seconds: float) -> None:
        self._run(lambda: self.player.seek(seconds, "relative", "exact"))

    def frame_step(self, forward: bool) -> None:
        self._run(lambda: self.player.command("frame-step" if forward else "frame-back-step"))

    def change_volume(self, delta: float) -> None:
        if self.player is None:
            return
        volume = min(100.0, max(0.0, (self._prop("volume") or 0) + delta))
        self.player.volume = volume
        self.player.mute = False
        self.volume.set(volume / 100)
        self.status.configure(text=f"音量 {volume:.0f}%")

    def toggle_mute(self) -> None:
        if self.player is not None:
            self.player.mute = not self.player.mute

    def set_speed(self, speed: float) -> None:
        if self.player is not None:
            self.player.speed = speed
        self.speed_button.configure(text=f"速度 {speed_label(speed)}")

    def _on_seek_drag(self, fraction: float) -> None:
        duration = self._prop("duration")
        if duration:
            self._run(lambda: self.player.seek(fraction * duration, "absolute", "keyframes"))
            self.time_label.configure(text=format_duration(fraction * duration))

    def _on_seek_release(self, fraction: float) -> None:
        duration = self._prop("duration")
        if duration:
            self._run(lambda: self.player.seek(fraction * duration, "absolute", "exact"))

    def _on_volume(self, fraction: float) -> None:
        if self.player is not None:
            self.player.volume = fraction * 100
            self.player.mute = False

    # ---------------------------------------------------------- 視窗模式
    def toggle_playlist(self) -> None:
        self.show_playlist = not self.show_playlist
        if self.show_playlist:
            self.playlist_frame.grid()
        else:
            self.playlist_frame.grid_remove()
        self.btn_playlist.configure(text="隱藏清單" if self.show_playlist else "播放清單")

    def set_fullscreen(self, on: bool) -> None:
        if on == self.fullscreen:
            return
        self.fullscreen = on
        if on:
            for widget in self._chrome:
                widget.grid_remove()
            self.playlist_frame.grid_remove()
        else:
            for widget in self._chrome:
                widget.grid()
            if self.show_playlist:
                self.playlist_frame.grid()
        self.root.attributes("-fullscreen", on)
        if self.player is not None:
            try:  # 全螢幕時用 mpv 內建的控制列（滑鼠移動時才出現）
                self.player.command("script-message", "osc-visibility", "auto" if on else "never", "no_osd")
            except Exception:
                pass
        self.video.focus_set()

    # ---------------------------------------------------------- 開檔 / 轉檔
    def choose_files(self) -> None:
        patterns = " ".join(f"*{ext} *{ext.upper()}" for ext in PLAYABLE_EXTENSIONS)
        files = filedialog.askopenfilenames(parent=self.root, title="選擇要播放的影片",
                                            filetypes=[("影片檔", patterns), ("所有檔案", "*.*")])
        if files:
            self.add_paths(files, play=True)

    def choose_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self.root, title="選擇有影片的資料夾（含子資料夾）")
        if folder:
            self.add_paths([folder], play=True)

    def open_converter(self) -> None:
        sel = self.listbox.curselection()
        if sel:
            paths = [str(self.playlist[i]) for i in sel]
        elif self.current is not None:
            paths = [str(self.playlist[self.current])]
        else:
            paths = []
        if self.converter is not None and not self.converter.destroyed:
            window = self.converter.root
            window.deiconify()
            window.lift()
            if paths and not self.converter._is_busy():
                self.converter.add_paths(paths)
            return
        window = tk.Toplevel(self.root)
        self.converter = ConverterApp(window, paths, dnd_files=self.dnd_files)  # type: ignore[arg-type]

    # ---------------------------------------------------------- 鍵盤
    def _bind_keys(self) -> None:
        keys: Dict[str, Callable[[], None]] = {
            "<space>": self.toggle_pause, "<k>": self.toggle_pause,
            "<Left>": lambda: self.seek_relative(-5), "<Right>": lambda: self.seek_relative(5),
            "<Shift-Left>": lambda: self.seek_relative(-30), "<Shift-Right>": lambda: self.seek_relative(30),
            "<Up>": lambda: self.change_volume(5), "<Down>": lambda: self.change_volume(-5),
            "<f>": lambda: self.set_fullscreen(not self.fullscreen), "<F11>": lambda: self.set_fullscreen(not self.fullscreen),
            "<Escape>": lambda: self.set_fullscreen(False),
            "<n>": self.next, "<Next>": self.next, "<p>": self.previous, "<Prior>": self.previous,
            "<m>": self.toggle_mute, "<period>": lambda: self.frame_step(True), "<comma>": lambda: self.frame_step(False),
            "<Control-o>": self.choose_files,
        }
        for sequence, action in keys.items():
            self.root.bind(sequence, lambda event, action=action: self._key(event, action))

    def _key(self, event: "tk.Event", action: Callable[[], None]) -> Optional[str]:
        # 播放清單有焦點時，上下鍵用來選影片
        if isinstance(event.widget, tk.Listbox) and event.keysym in ("Up", "Down", "Prior", "Next"):
            return None
        if isinstance(event.widget, tk.Entry):
            return None
        action()
        return "break"

    # ---------------------------------------------------------- 定時更新
    def _tick(self) -> None:
        if self.closing:
            return
        try:
            while True:
                self._handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        if self.player is not None:
            self._refresh_progress()
        self.root.after(200, self._tick)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "end-file":
            reason = event[1]
            # 沒有音效卡時 mpv 也會回報錯誤，但影片其實已經播完，所以只有「完全打不開」才算失敗
            if reason == END_EOF or (reason == END_ERROR and self.loaded):
                self.pending_advance = True
            elif reason == END_ERROR and self.current is not None:
                name = self.playlist[self.current].name
                detail = f"（{self.last_error}）" if self.last_error else ""
                self.status.configure(text=f"無法播放：{name}{detail}")
                self.pending_advance = True
        elif kind == "file-loaded":
            self.info_text = ""
            self.loaded = True
        elif kind == "click":
            self.root.focus_force()
            self.video.focus_set()
            self._run(lambda: setattr(self.player, "pause", not self.player.pause))
        elif kind == "toggle_fullscreen":
            self.set_fullscreen(not self.fullscreen)
        elif kind == "volume":
            self.change_volume(event[1])
        elif kind == "log":
            self.last_error = event[1][-160:]
            if "audio device" in event[1]:
                self.no_audio_device = True

    def _refresh_progress(self) -> None:
        idle = self._idle()
        if self.pending_advance and idle:
            self.pending_advance = False
            if self.current is not None and self.current + 1 < len(self.playlist):
                self.play_index(self.current + 1)
                return
            if not self.status.cget("text").startswith("無法播放"):
                self.status.configure(text="播放完畢")
            self.current = None
            self.root.title(PLAYER_TITLE)
            self._refresh_playlist_title()
        elif self.pending_advance and not idle and self._prop("path"):
            self.pending_advance = False  # 使用者已經開始播別的影片

        self._update_placeholder()
        has_media = self.current is not None and not idle
        position = self._prop("time_pos") if has_media else None
        duration = self._prop("duration") if has_media else None
        if not self.seekbar.dragging:
            self.time_label.configure(text=format_duration(position or 0))
            self.seekbar.set((position or 0) / duration if duration else 0.0)
        self.duration_label.configure(text=format_duration(duration or 0))
        self.seekbar.set_enabled(bool(duration))

        paused = bool(self._prop("pause")) or not has_media
        self.btn_play.configure(text="▶ 播放" if paused else "❚❚ 暫停")
        self.btn_prev.set_enabled(has_media)
        self.btn_next.set_enabled(has_media and self.current is not None and self.current + 1 < len(self.playlist))
        muted = bool(self._prop("mute"))
        self.btn_mute.configure(text="靜音中" if muted else "音量", fg="#f28b82" if muted else FG)
        if not self.volume.dragging:
            self.volume.set((self._prop("volume") or 0) / 100)

        if has_media and not self.info_text:
            self.info_text = describe_video(self._prop("video_format"), self._prop("video_out_params")
                                            or self._prop("video_params"),
                                            self._prop("container_fps") or self._prop("estimated_vf_fps"),
                                            self._prop("hwdec_current"))
            if self.info_text:
                name = self.playlist[self.current].name  # type: ignore[index]
                note = "　·　找不到音效裝置，沒有聲音" if self.no_audio_device else ""
                self.status.configure(text=f"{self.current + 1} / {len(self.playlist)}　{name}　·　{self.info_text}{note}")  # type: ignore[operator]

    # ---------------------------------------------------------- 關閉
    def close(self) -> None:
        converter = self.converter
        if converter is not None and not converter.destroyed and converter._is_busy():
            if not messagebox.askyesno(PLAYER_TITLE, "轉檔還在進行中，確定要取消並離開嗎？", parent=self.root):
                return
            converter.cancel_event.set()
            self.status.configure(text="正在取消轉檔…")
            self._wait_converter_then_close(time.monotonic())
            return
        self._shutdown()

    def _wait_converter_then_close(self, started: float) -> None:
        converter = self.converter
        if converter is not None and converter._is_busy() and time.monotonic() - started < 15:
            self.root.after(200, lambda: self._wait_converter_then_close(started))
            return
        self._shutdown()

    def _shutdown(self) -> None:
        self.closing = True
        if self.player is not None:
            try:
                self.player.terminate()
            except Exception:
                pass
            self.player = None
        self.root.destroy()


# --------------------------------------------------------------------------
# 自動建置用的自我檢查
# --------------------------------------------------------------------------

def frame_brightness(player: Any) -> Optional[float]:
    """目前畫面的平均亮度（0~255），用來確認影片真的有畫出來（不是一片黑）。"""
    for mode in ("window", "video"):
        try:
            shot = player.command("screenshot-raw", mode)
            data, w, h, stride = shot["data"], shot["w"], shot["h"], shot["stride"]
        except Exception:
            continue
        total = count = 0
        for y in range(0, h, max(1, h // 40)):
            row = y * stride
            for x in range(0, w, max(1, w // 40)):
                i = row + x * 4  # bgr0
                total += (data[i] + data[i + 1] + data[i + 2]) / 3
                count += 1
        return total / count if count else None
    return None


def _smoke_test(app: PlayerApp, report: Path, started: float) -> None:
    """播放第一支影片，確認畫面真的在跑、全螢幕與轉檔視窗能開，然後寫報告並關閉。"""
    position = app._prop("time_pos") or 0
    if app.player is not None and position < 1.0 and time.monotonic() - started < 40:
        app.root.after(250, lambda: _smoke_test(app, report, started))
        return
    lines = [f"version={__version__}", f"player_ok={app.player is not None}", f"items={len(app.playlist)}"]
    if app.player is not None:
        params = app._prop("video_params") or {}
        lines += [
            f"mpv={app.mpv_version}",
            f"playing={position >= 1.0}",
            f"time_pos={position:.2f}",
            f"vo={app._prop('current_vo')}",
            f"hwdec={app._prop('hwdec_current')}",
            f"gamma={params.get('gamma')}",
            f"brightness={frame_brightness(app.player) or 0:.1f}",
            f"info={describe_video(app._prop('video_format'), app._prop('video_out_params') or params, app._prop('container_fps'), app._prop('hwdec_current'))}",
        ]
        app.set_fullscreen(True)
        app.root.update()
        app.set_fullscreen(False)
        app.root.update()
        lines.append(f"fullscreen_toggle={'ok' if not app.fullscreen else 'stuck'}")
        app.open_converter()
        app.root.update()
        converter = app.converter
        lines.append(f"converter_window={'ok' if converter is not None and not converter.destroyed else 'missing'}")
        if converter is not None and converter.tools is not None:
            lines.append(f"converter_ffmpeg={converter.tools.ffmpeg}")
    else:
        lines.append(f"error={app.player_error.splitlines()[0] if app.player_error else ''}")
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    app._shutdown()


def main(paths: Sequence[str] = ()) -> int:
    if sys.platform.startswith("win"):
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:
            pass
    root, dnd_files = _make_root()
    setup_style(root)
    set_window_icon(root)
    app = PlayerApp(root, paths, dnd_files=dnd_files)
    report = os.environ.get(SMOKE_TEST_ENV)
    if report:
        root.after(500, lambda: _smoke_test(app, Path(report), time.monotonic()))
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
