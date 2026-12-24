# iPhone 影片播放器與轉檔工具

專門處理 iPhone 拍的 **HEVC (H.265) / HDR（杜比視界）** 影片（`.MOV`）：

- **播放器**：直接播放，不用轉檔。HDR 顏色正常、直拍影片自動轉正，Windows 也不必購買 HEVC 延伸模組。
- **轉檔工具**：轉成任何電腦、手機、電視、網站都能播放的 H.264 MP4，並保留拍攝日期與 GPS 位置。

![播放器畫面](docs/player.png)

## Windows 免安裝版（exe）

不想安裝 Python 的話，直接下載打包好的版本（播放核心 mpv 和 ffmpeg 都已經包在裡面）：

1. 到 GitHub 專案頁面的 **Releases** 下載 `iPhoneVideoConverter-版本-windows-x64.zip`。
   還沒有 Release 的話：到 **Actions** 分頁，點最新一次成功（綠色勾勾）的「Build Windows exe」，
   在頁面下方「Artifacts」下載 `iPhoneVideoConverter-windows-x64`（需要登入 GitHub）。
2. 解壓縮後，雙擊 **`iPhone影片播放器.exe`** 就能看影片。

```
iPhoneVideoConverter\
  iPhone影片播放器.exe  ← 播放器（也能從這裡開啟轉檔）
  iPhone影片轉檔.exe    ← 只開轉檔視窗
  iphone-convert.exe    ← 命令列轉檔（參數見下方「命令列」）
  _internal\  mpv\  ffmpeg\   ← 程式需要的檔案
  使用說明.txt
```

- 請保持整個資料夾完整，不要只把 exe 單獨複製出去。
- 第一次執行時 Windows 可能出現「Windows 已保護您的電腦」（因為這個 exe 沒有數位簽章），按「其他資訊」→「仍要執行」即可。
- 想雙擊 `.MOV` 就用它播放：在影片上按右鍵 →「開啟檔案」→「選擇其他應用程式」→ 找到 `iPhone影片播放器.exe`，勾選「一律使用此應用程式」。

## 播放器

- 按「開啟影片」或「開啟資料夾」，或直接把影片拖進視窗（也可以拖到 exe 上）。
- 支援 HEVC、H.264、杜比視界 / HLG HDR（轉成一般螢幕看起來正常的顏色）、直拍影片、硬體解碼（4K 也順）。
- 播放清單：自動播下一部，點兩下播放清單裡的影片可切換。
- 速度 0.25x～2x，適合看 iPhone 慢動作影片。
- 按「轉成 MP4…」會開啟轉檔視窗，帶入播放清單裡選取的影片（沒選就帶入正在播的那部）。

| 操作 | 鍵盤 | 滑鼠 |
|---|---|---|
| 播放 / 暫停 | 空白鍵 | 在畫面上點一下 |
| 全螢幕 / 離開 | F 或 F11 / Esc | 在畫面上點兩下 |
| 倒退 / 快轉 5 秒（加 Shift 為 30 秒） | ← / → | 拖曳或點進度條 |
| 音量 | ↑ / ↓ | 滾輪、音量條 |
| 下一部 / 上一部 | N 或 Page Down / P 或 Page Up | |
| 靜音 | M | |
| 逐格倒退 / 前進 | , / . | |
| 開啟影片 | Ctrl+O | |

全螢幕時，把滑鼠移到畫面下方會出現播放控制列。

## 轉檔工具

![轉檔視窗](docs/converter.png)

為什麼需要轉檔？iPhone 預設用「高效率」格式錄影（HEVC），iPhone 12 之後還會錄成 HDR。這種影片在舊電腦、電視、投影機、部分剪輯軟體和網站上無法播放，HDR 影片上傳後顏色還會**發白、偏灰**。

| 項目 | 處理方式 |
|---|---|
| 影像 | HEVC → H.264（相容性最好）。原本就是 H.264 的直接複製，不損失畫質 |
| HDR | 用色調映射 (tone mapping) 轉成 SDR，顏色接近原貌，不會發白 |
| 直拍影片 | 自動轉正，任何播放器都不會躺著 |
| 音訊 | AAC 直接複製；其他格式轉成 AAC |
| 拍攝資訊 | 保留拍攝日期、GPS 位置、手機型號；檔案時間設成拍攝時間 |
| 安全性 | 原始檔完全不動；轉檔中途取消或失敗不會留下壞掉的檔案 |
| 批次 | 可一次加入多支影片或整個資料夾（含子資料夾）；已轉好的會自動略過 |

轉檔視窗：按「加入影片…」或「加入資料夾…」→ 視需要調整設定 → 按「開始轉檔」。
轉好的影片預設放在原影片旁邊的 `converted` 資料夾，檔名相同、副檔名改成 `.mp4`。

### 命令列

```bash
python -m iphone_converter IMG_0001.MOV
```

```bash
python -m iphone_converter "D:\iPhone 影片" -o "D:\轉好的影片"
```

```bash
python -m iphone_converter IMG_0001.MOV -r 1080 -q small
```

（免安裝版把 `python -m iphone_converter` 換成 `iphone-convert.exe`。Windows 上也可以把影片拖到 `convert.bat` 上直接轉檔。）

| 參數 | 說明 |
|---|---|
| `-o 資料夾` | 輸出資料夾。從資料夾找到的影片會保留子資料夾結構。預設：每支影片旁的 `converted` |
| `-m h264` / `-m remux` | `h264`（預設）：轉成 H.264。`remux`：只把 MOV 換成 MP4 封裝，不重新編碼，最快且保留 HDR，但影像仍是 HEVC |
| `-q high` / `standard` / `small` | 畫質：高畫質 (CRF 18)／標準 (CRF 20，預設)／省空間 (CRF 23) |
| `--crf 0-51` | 自訂畫質，數字越小畫質越好、檔案越大 |
| `-r 2160/1440/1080/720/480` | 限制解析度（以短邊計算，直拍橫拍都適用），不會放大 |
| `--preset` | 編碼速度 `veryfast` … `medium`（預設）… `slow`，越慢檔案越小 |
| `-y` | 輸出檔已存在時覆寫（預設略過） |
| `--no-recursive` | 資料夾只處理第一層 |
| `-n` / `--dry-run` | 只列出每支影片的格式、會怎麼轉、ffmpeg 指令，不實際轉檔 |
| `--ffmpeg 路徑` | 指定 ffmpeg 位置（也可以用環境變數 `FFMPEG_PATH`） |
| `--player [影片…]` | 開啟播放器 |

輸入 `python -m iphone_converter --help` 可以看到完整說明。

## 用 Python 執行（不用 exe）

需要 **Python 3.9 以上**、**ffmpeg**（轉檔用）和 **libmpv**（播放用），再安裝 Python 套件：

```bash
pip install mpv tkinterdnd2
```

（`mpv` 是播放器需要的；`tkinterdnd2` 是選用的，可以把檔案拖進視窗。）

| 系統 | 安裝 ffmpeg 與 libmpv |
|---|---|
| Windows | `winget install Gyan.FFmpeg`；libmpv 請下載 [mpv-winbuild](https://github.com/shinchiro/mpv-winbuild-cmake/releases) 的 `mpv-dev-x86_64-….7z`，把裡面的 `libmpv-2.dll` 放到本程式資料夾裡的 `mpv\` |
| macOS | `brew install ffmpeg mpv python-tk` |
| Linux | `sudo apt install ffmpeg libmpv2 python3-tk` |

Windows 安裝 Python 時記得勾選「Add python.exe to PATH」。下載本程式：GitHub 頁面上按 **Code → Download ZIP**，解壓縮。

| 要開啟 | Windows | macOS | 任何系統 |
|---|---|---|---|
| 播放器 | 雙擊 `start_player.pyw` | 雙擊 `start_player.command` | `python -m iphone_converter --player` |
| 轉檔視窗 | 雙擊 `start_gui.pyw` | 雙擊 `start_gui.command` | `python -m iphone_converter` |

（macOS 第一次雙擊 `.command` 若被擋，按右鍵 → 打開。）

## 常見問題

**播放器畫面一片黑或很卡？**
先更新顯示卡驅動程式。還是不行的話，可以設定環境變數 `IPHONE_PLAYER_VO` 改用其他畫面輸出方式（Windows 可試 `direct3d`），再重新開啟播放器。

**播放器沒有聲音？**
狀態列出現「找不到音效裝置，沒有聲音」時，代表電腦目前沒有可用的喇叭或耳機；接上後重新播放即可。也請確認沒有按到靜音（M 鍵）。

**轉出來的檔案比原檔大？**
H.264 的壓縮效率比 HEVC 差，同樣畫質下檔案大約會變成 1.5～2 倍。想要小一點，可以選「省空間」或把解析度限制在 1080p。

**轉 4K 影片很慢？**
4K HDR 影片要先做色彩轉換再重新編碼，很吃 CPU。可以把「編碼速度」選「較快」，或限制成 1080p，速度會快很多。

**想保留 HDR 效果？**
選「只換成 MP4 封裝」（`-m remux`），影像不會被重新編碼，HDR 和畫質都保留，但播放的裝置要支援 HEVC。

**以後拍的影片能不能直接是 H.264？**
可以。iPhone 的「設定 → 相機 → 格式」選「最相容」，之後錄的影片就是 H.264（檔案會比較大）。
另外「設定 → 照片 → 傳輸到 Mac 或 PC」選「自動」，用傳輸線匯入電腦時 iPhone 也會自動轉檔。

**iPhone 15 Pro 的空間影片、iPhone 16 的空間音訊？**
空間影片會以一般 2D 影片播放或轉檔。音訊會優先使用影片裡的一般 AAC 音軌，空間音訊本身不會保留；如果影片裡沒有 ffmpeg 能讀取的音軌，轉出來會沒有聲音（記錄裡會註明「來源沒有可用的音訊」）。

## 開發

```bash
pip install pytest mpv
python -m pytest
```

測試會用 ffmpeg 自動產生模擬 iPhone 的小影片（HDR、直拍、含 GPS 等資訊），驗證轉檔結果、拍攝資訊、HDR 顏色、取消與錯誤處理；有 libmpv 和螢幕時也會實際開啟播放器播放（Linux 可用 `xvfb-run -a python -m pytest`）。

### 自己打包 exe

在 Windows 上雙擊 **`build_exe.bat`**，或在命令提示字元執行：

```bash
py -3 -m pip install pyinstaller tkinterdnd2 mpv py7zr
```

```bash
py -3 packaging\build_exe.py --smoke-test
```

它會自動下載 ffmpeg 和 libmpv、用 PyInstaller 打包、實際用 exe 播放並轉一支測試影片確認能用，最後產生：

- `dist\iPhoneVideoConverter\`：程式資料夾
- `dist\iPhoneVideoConverter-版本-windows-x64.zip`：要分享給別人時傳這個

參數：`--ffmpeg-dir 資料夾` / `--mpv-dir 資料夾` 使用自己準備的 ffmpeg / libmpv（不自動下載）；`--no-ffmpeg` / `--no-mpv` 不放入。

GitHub 上每次推送都會由 `.github/workflows/build-exe.yml` 在 Windows 環境自動打包、測試並上傳 exe；推送 `v` 開頭的標籤（例如 `v1.0.0`）或在 GitHub 上發佈 Release 時，會把 zip 附加到該 Release。

### 專案結構

```
iphone_converter/
  core.py     找 ffmpeg、讀取影片資訊、組 ffmpeg 指令、執行與進度回報
  cli.py      命令列介面
  gui.py      轉檔視窗（tkinter）
  player.py   播放器（tkinter + libmpv）
  assets/     程式圖示
packaging/    打包 exe 用的腳本與 PyInstaller 設定
tests/        自動測試
start_player.* / start_gui.* / convert.bat / build_exe.bat   各平台的啟動與打包方式
```
