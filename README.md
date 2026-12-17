# iPhone 影片轉檔工具

把 iPhone 拍的 **HEVC (H.265) / HDR（杜比視界）** 影片（`.MOV`）轉成 **任何電腦、手機、電視、網站都能播放的 H.264 MP4**，並保留拍攝日期與 GPS 位置。

有視窗版（點按鈕就能用），也有命令列版（可以一次轉整個資料夾）。

![視窗版畫面](docs/screenshot.png)

## 為什麼需要轉檔？

iPhone 預設用「高效率」格式錄影（HEVC），iPhone 12 之後還會錄成 HDR（杜比視界 / HLG）。這種影片在很多地方會出問題：

- Windows 通常要另外購買「HEVC 影片延伸模組」才能播放
- 舊電腦、電視、投影機、部分剪輯軟體和網站不支援
- HDR 影片在一般螢幕或上傳後顏色**發白、偏灰**

這個工具會：

| 項目 | 處理方式 |
|---|---|
| 影像 | HEVC → H.264（相容性最好）。原本就是 H.264 的直接複製，不損失畫質 |
| HDR | 用色調映射 (tone mapping) 轉成 SDR，顏色接近原貌，不會發白 |
| 直拍影片 | 自動轉正，任何播放器都不會躺著 |
| 音訊 | AAC 直接複製；其他格式轉成 AAC |
| 拍攝資訊 | 保留拍攝日期、GPS 位置、手機型號；檔案時間設成拍攝時間 |
| 安全性 | 原始檔完全不動；轉檔中途取消或失敗不會留下壞掉的檔案 |
| 批次 | 可一次加入多支影片或整個資料夾（含子資料夾）；已轉好的會自動略過 |

## Windows 免安裝版（exe）

不想安裝 Python 和 ffmpeg 的話，直接下載打包好的版本：

1. 到 GitHub 專案頁面的 **Actions** 分頁，點最新一次成功（綠色勾勾）的「Build Windows exe」。
   如果專案有發佈 **Releases**，也可以直接在 Releases 下載 `iPhoneVideoConverter-版本-windows-x64.zip`。
2. 在頁面下方「Artifacts」下載 `iPhoneVideoConverter-windows-x64`（需要登入 GitHub）。
3. 解壓縮後，雙擊 **`iPhone影片轉檔.exe`** 就能使用（ffmpeg 已經包在裡面）。

```
iPhoneVideoConverter\
  iPhone影片轉檔.exe    ← 雙擊開啟視窗版；也可以把影片拖到它上面
  iphone-convert.exe    ← 命令列版（參數同下方「命令列」）
  _internal\            ← 程式需要的檔案
  ffmpeg\               ← 內建的 ffmpeg
  使用說明.txt
```

- 請保持整個資料夾完整，不要只把 exe 單獨複製出去。
- 第一次執行時 Windows 可能出現「Windows 已保護您的電腦」（因為這個 exe 沒有數位簽章），按「其他資訊」→「仍要執行」即可。

## 安裝（用 Python 執行）

需要兩樣東西：**Python 3.9 以上** 和 **ffmpeg**。本程式本身不需要安裝其他套件。

### Windows

1. 安裝 Python：到 <https://www.python.org/downloads/> 下載安裝，**安裝時記得勾選「Add python.exe to PATH」**。
2. 安裝 ffmpeg：開啟「命令提示字元」，執行

   ```bash
   winget install Gyan.FFmpeg
   ```

   （或到 <https://www.gyan.dev/ffmpeg/builds/> 下載 `ffmpeg-release-essentials.zip`，把裡面的 `bin` 資料夾解壓縮到本程式資料夾裡的 `ffmpeg\bin\`。）
3. 下載本程式：GitHub 頁面上按 **Code → Download ZIP**，解壓縮。

### macOS

```bash
brew install ffmpeg python-tk
```

（沒有 Homebrew 的話，也可以到 python.org 下載 Python 安裝檔，它內建視窗介面需要的 Tk。）

### Linux

```bash
sudo apt install ffmpeg python3-tk
```

## 使用方式

### 視窗版（最簡單）

- **Windows**：雙擊 `start_gui.pyw`
- **macOS**：雙擊 `start_gui.command`（第一次若被擋，按右鍵 → 打開）
- **任何系統**：在程式資料夾執行 `python -m iphone_converter`

步驟：按「加入影片…」或「加入資料夾…」→ 視需要調整設定 → 按「開始轉檔」。
轉好的影片預設放在原影片旁邊的 `converted` 資料夾，檔名相同、副檔名改成 `.mp4`。

> 想直接把檔案拖進視窗？另外安裝 `pip install tkinterdnd2` 即可啟用拖放。

### Windows 拖曳轉檔

把影片或資料夾直接拖到 `convert.bat` 上，就會用預設設定開始轉檔。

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

輸入 `python -m iphone_converter --help` 可以看到完整說明。

## 常見問題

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
空間影片會轉成一般 2D 影片。音訊會優先使用影片裡的一般 AAC 音軌，空間音訊本身不會保留；如果影片裡沒有 ffmpeg 能讀取的音軌，轉出來會沒有聲音（記錄裡會註明「來源沒有可用的音訊」）。

## 開發

```bash
pip install pytest
python -m pytest
```

測試會用 ffmpeg 自動產生模擬 iPhone 的小影片（HDR、直拍、含 GPS 等資訊），驗證轉檔結果、拍攝資訊、HDR 顏色、取消與錯誤處理。

### 自己打包 exe

在 Windows 上雙擊 **`build_exe.bat`**，或在命令提示字元執行：

```bash
py -3 -m pip install pyinstaller tkinterdnd2
```

```bash
py -3 packaging\build_exe.py --smoke-test
```

它會自動下載 ffmpeg、用 PyInstaller 打包、實際用 exe 轉一支測試影片確認能用，最後產生：

- `dist\iPhoneVideoConverter\`：程式資料夾
- `dist\iPhoneVideoConverter-版本-windows-x64.zip`：要分享給別人時傳這個

參數：`--ffmpeg-dir 資料夾` 使用自己準備的 ffmpeg（不自動下載）；`--no-ffmpeg` 不放入 ffmpeg。

GitHub 上每次推送都會由 `.github/workflows/build-exe.yml` 在 Windows 環境自動打包、測試並上傳 exe；推送 `v` 開頭的標籤（例如 `v1.0.0`）會自動建立 Release。

### 專案結構

```
iphone_converter/
  core.py   找 ffmpeg、讀取影片資訊、組 ffmpeg 指令、執行與進度回報
  cli.py    命令列介面
  gui.py    視窗介面（tkinter）
  assets/   程式圖示
packaging/  打包 exe 用的腳本與 PyInstaller 設定
tests/      自動測試
start_gui.pyw / start_gui.command / convert.bat / build_exe.bat   各平台的啟動與打包方式
```
