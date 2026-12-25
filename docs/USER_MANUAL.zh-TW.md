# Tonverk Sample Manager — 完整使用說明與操作手冊

🌐 [English User Manual](USER_MANUAL.md) | **繁體中文操作手冊** | [返回 README](../README.zh-TW.md)

> **版本**：`v0.2.1` · **支援硬體**：Elektron Tonverk（OS 1.3 – OS 1.5 / 1.6+）  
> **執行環境**：Python 3.11 – 3.14（CLI 核心完全零外部依賴；桌面 GUI 選配 `PySide6`；Grainer / Single Player 轉檔選配 `ffmpeg`）

---

## 目錄

1. [安全作業守則（操作前必讀）](#1-安全作業守則操作前必讀)
2. [快速入門教學（Tutorials）](#2-快速入門教學)
3. [Tonverk SD 卡目錄架構與分類樹總覽](#3-tonverk-sd-卡目錄架構與分類樹總覽)
4. [各機台標準操作手冊（How-To SOPs）](#4-各機台標準操作手冊)
   - [4.1 Subtracks 鼓組（`.eldrum`）](#41-subtracks-鼓組eldrum)
   - [4.2 Wavefinder / Waveswarmer 波表正規化與整理](#42-wavefinder--waveswarmer-波表正規化與整理)
   - [4.3 Multi Player（`.elmulti`）健檢、修復與分類](#43-multi-playerelmulti健檢修復與分類)
   - [4.4 Grainer 顆粒合成樣本策展](#44-grainer-顆粒合成樣本策展)
   - [4.5 Single Player 與 OS 1.5 Stretcher 策展](#45-single-player-與-os-15-stretcher-策展)
   - [4.6 全 SD 卡幽靈檔清理與安全退出](#46-全-sd-卡幽靈檔清理與安全退出)
5. [桌面視窗版（PySide6 GUI Workbench）操作指南](#5-桌面視窗版pyside6-gui-workbench操作指南)
6. [完整 CLI 指令參考與結束碼](#6-完整-cli-指令參考與結束碼)
7. [`config.toml` 設定檔完整參考](#7-configtoml-設定檔完整參考)
8. [核心 DSP、MIR 與安全機制原理解析](#8-核心-dspmir-與安全機制原理解析)
9. [常見問題排解與災難回復指南](#9-常見問題排解與災難回復指南)

---

## 1. 安全作業守則（操作前必讀）

在對真實 Elektron Tonverk SD 卡執行任何寫入前，請務必遵守以下**四條鐵律**：

1. **先做整張 SD 卡離線完整備份**：首次執行任何寫入指令前，請先將整張 SD 卡（尤其是 `User/Projects/` 與 `User/Presets/`）完整備份至電腦硬碟。
2. **所有異動一律先跑 `--dry-run`**：每個會修改檔案的指令皆支援 `--dry-run`（或專屬的唯讀 `preview` / `audit` 指令），確認預覽清單無誤後再移除 `--dry-run` 執行。
3. **嚴禁更動 `Elektron/` 與 `.system/`**：本工具只管理 `User/` 目錄，對原始音色庫（`Samples/`）嚴格保持 **100% 唯讀**；`clean-sd --all` 會完整保留 `.system/` 與 macOS 系統卷宗目錄（`.Spotlight-V100`、`.Trashes`、`.fseventsd`、`.TemporaryItems`）。
4. **每次拔卡前必做幽靈檔清理與安全退出**：macOS Finder 只要瀏覽過 exFAT SD 卡就會產生 `._*` 與 `.DS_Store` 幽靈檔。建議每次作業結束皆執行 `python3 run.py clean-sd --all --eject`。

---

## 2. 快速入門教學

### 2.1 安裝與環境準備

```bash
# 下載專案
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager

# 選配：安裝為可編輯套件，即可在任意目錄使用 `tonverk-mgr` 指令
pip install -e .

# 選配：安裝桌面視窗版 GUI 所需之 PySide6
pip install -e ".[gui]"
```

若需使用 `grainer-curate` 或 `single-curate`（48 kHz 轉檔與音量正規化），請安裝外部 `ffmpeg`：
- **macOS**：`brew install ffmpeg`
- **Windows**：`winget install Gyan.FFmpeg`
- **Linux (Debian/Ubuntu)**：`sudo apt install ffmpeg`

### 2.2 30 秒零風險沙盒體驗（免插 SD 卡）

還沒插入 SD 卡？直接執行內建的零依賴合成沙盒，體驗所有核心流程：

```bash
python3 run.py demo
```

此指令會在 `./sandbox_tonverk/` 自動合成虛擬 Tonverk SD 卡（包含鼓組 One-Shot、128 BPM Loop、256 幀 Serum 波表，以及故意製造 NFD/NFC 編碼斷鏈的 `.elmulti` 樂器），並自動跑完唯讀預覽與健檢。測試後可隨時刪除 `./sandbox_tonverk/`。

### 2.3 首次連接真實 Tonverk SD 卡（完全唯讀）

1. 插入 Tonverk SD 卡（或於 Tonverk 切換至 USB Disk Mode）。
2. 自動偵測 SD 卡路徑並產生 `config.toml`：
   ```bash
   python3 run.py init
   ```
   *（若要覆寫既有 `config.toml`，請加上 `--force`。）*
3. 執行環境與路徑體檢（檢查 Python 版本、設定檔、`ffmpeg` 是否支援 `libsoxr`、`PySide6` 與 SD 卡掛載狀態）：
   ```bash
   python3 run.py doctor
   ```
4. 執行全機唯讀健康檢查（100% 不寫入任何檔案）：
   ```bash
   python3 run.py multi-audit --show-issues
   python3 run.py wt-audit
   python3 run.py preview
   ```

> **Windows 使用者提醒**：請編輯 `config.toml` 將路徑改為您的磁碟機代號（例如 `source_root = "E:/Samples"`、`user_root = "E:/User"`），使用正斜線 `/` 即可跨平台正常運作。

---

## 3. Tonverk SD 卡目錄架構與分類樹總覽

Tonverk 採用全域音色池參照機制（專案檔僅記錄路徑而非內嵌音檔），因此隨意搬動已被專案引用的檔案會造成斷鏈。本工具所有搬移操作均內建 **Ref-Lock** 保護機制。

```text
/Volumes/TONVERK/                       # SD 卡根目錄（Windows 為 E:/ 等）
├── .system/                            # [嚴禁動] Tonverk 系統與當前專案狀態
├── Elektron/                           # [嚴禁動] 原廠唯讀音色庫
├── Samples/                            # [唯讀來源] 原始樣本庫（source_root）
└── User/                               # [本工具管理範圍]
    ├── Projects/                       # [唯讀掃描] Ref-Lock 專案依賴掃描對象 (*.sst)
    ├── Presets/                        # [唯讀掃描] Ref-Lock 預設依賴掃描對象 (*.tvpst)
    ├── Recordings/                     # [唯讀來源] Grainer 0-User Rec 來源
    ├── Drum Sets/                      # Subtracks .eldrum 鼓組（依樂風分層或扁平）
    │   └── <樂風>/<樂風> <鼓類>-01.eldrum
    ├── Wavetables/                     # Wavefinder / Waveswarmer 音色優先分類樹
    │   ├── 00-User/                    # 預留給 OS 1.5 Wavetable Recorder
    │   ├── 01-Analog/
    │   ├── 02-Basics/
    │   ├── 03-FM-Metallic/
    │   ├── 04-Digital-LoFi/
    │   ├── 05-Spectral-Chill/
    │   ├── 06-Bass-Growl/
    │   ├── 07-Vocal-Formant/
    │   ├── 08-Instruments/ (1-Keys-Bass .. 4-Mallets-World)
    │   ├── 09-Chirp-FX-Mod/ (1-Chirp-Noise-FX, 2-Utility-LFO)
    │   └── 10-Raw-512/ (1-Synth-Basic .. 4-Utility-LFO，自動加 _wt512r.wav)
    ├── Multi-sampled Instruments/      # Multi Player .elmulti（方案 A 分類樹）
    │   ├── 1-Digitone/ (1-Bass, 2-Keys-Bell, 3-Pad-Atmos, 4-Lead-Pluck)
    │   ├── 2-MiniFreak/ (1-Bass, 2-Keys-Strings, 3-Pad-Chord, 4-Presets A-M, 5-Presets N-Z)
    │   ├── 3-Syntakt/
    │   ├── 4-Instruments/ (1-Bass, 2-Pad-Atmos, 3-Keys-Bell, 4-Lead-Pluck)
    │   └── 4-Custom-Auto/
    └── Single Samples/                 # Grainer / Single Player / OS 1.5 Stretcher
        ├── 0-User Rec/
        ├── 1-Drum hits/ (1-Kick-808, 2-Snare-Rim-Clap, 3-Hat-Perc)
        ├── 2-Tonal/ (Basses, Chords, Drones, Leads, Pads, Phrases)
        ├── 3-Textures/ (1-Ambience, 2-Found Sounds)
        ├── 4-FX/
        └── 5-Loops/ (1-Breaks-Jungle, 2-Drum-Machines, 3-Bass-Acid, 4-Music-Kits)
```

---

## 4. 各機台標準操作手冊

### 4.1 Subtracks 鼓組（`.eldrum`）

自動掃描原始樣本庫、正規化樂風名稱、辨識 9 大鼓類（`Kick`、`Snare`、`Clap`、`Hat`、`Rim`、`Tom`、`Cymbal`、`Shaker`、`Perc`）、以四重訊號＋包絡自相關隔離 Loop、以內容雜湊去重，並每 8 顆打包為 Tonverk 標準 `.eldrum` 檔。

**標準作業流程（SOP）：**

```bash
# 步驟 1：檢視各頂層資料夾被萃取與合併後的樂風對應
python3 run.py inspect-genres

# 步驟 2：唯讀預覽打包結果、隔離的 Loop、未分類音檔與範例 .eldrum
python3 run.py preview --show-sample-toml
python3 run.py preview --genre "Dub Techno" --show-files --show-unclassified

# 步驟 3：正式匯出 .eldrum（預設 overwrite_policy="backup"，覆寫前會自動備份至 _backup/）
python3 run.py build --save-catalog

# 步驟 4：驗證所有 .eldrum 相對路徑無斷鏈、無 TOML 語法錯與無 ._* 幽靈檔
python3 run.py validate
```

**常用進階旗標：**
- `--genre "Dub Techno" --genre "Techno"`：僅處理指定樂風（可重複指定，大型 SD 卡掃描極快）。
- `--remainder skip` 或 `--min-partial 4`：略過未滿 8 格或少於門檻的零碎 Kit。
- `--flat` / `--group-by-genre`：切換扁平輸出或依 `<樂風>/` 子目錄分層。
- `--path-mode prefix_override --prefix "../../../Samples"`：於電腦本機離線產檔、稍後再複製至 SD 卡時使用。
- `--no-loop-filter` / `--no-dedup`：停用 Loop 過濾器或雜湊去重。

---

### 4.2 Wavefinder / Waveswarmer 波表正規化與整理

全盤掃描 `User/` 驗證 Wavefinder 規格、偵測缺少 `_wt512r` 後綴的硬體 8×512 Raw 波表、**無 SRC 重採樣**轉為原廠規格（**≤64 幀 / 48 kHz Header / 32-bit IEEE float Mono / 去每幀 DC Offset / 移除 `clm ` chunk**）、依純 PCM SHA-256 去重，並在 **Ref-Lock** 保護既有專案引用的前提下重整為 `00-User`–`10-Raw-512` 音色優先分類樹。

**標準作業流程（SOP）：**

```bash
# 步驟 1：唯讀掃描與 Ref-Lock 保護清單預覽
python3 run.py wt-audit --show-files

# 步驟 2：Dry-Run 完整整理預覽
python3 run.py wt-organize --dry-run

# 步驟 3：正式執行（寫入前會先建立經 SHA-256 校驗的本機冷備份 ./backups/wavetables_backup_<ts>/）
python3 run.py wt-organize

# 選配：依據遷移清單一鍵還原至整理前狀態
python3 run.py wt-rollback --dry-run
python3 run.py wt-rollback
```

---

### 4.3 Multi Player（`.elmulti`）健檢、修復與分類

一次根治 Multi Player 三大實機痛點：
1. **macOS NFD vs. Linux NFC 編碼斷鏈**（如 `Å`、`Ä`、`Ö`）與危險符號（如 `%`、`?`、`*`）。
2. **Auto-Sampler 32-bit float 峰值爆表（>1.05）**：以等樣本數線性增益縮放至 `-1.0 dBFS`（`0.89125`），**完全不改變總取樣數與檔頭大小**，保證所有 `trim-start` / `trim-end` 零偏移。
3. **頂層清單雜亂**：將未被引用的樂器歸類至方案 A 硬體／角色資料夾，Ref-Lock 樂器原位不動。

**標準作業流程（SOP）：**

```bash
# 步驟 1：全盤健檢並列出所有異常樂器與原因
python3 run.py multi-audit --show-issues

# 步驟 2：第一階段急救修復（ASCII 轉碼 + -1.0 dBFS 峰值修復，自動冷備份至 ./backups/）
python3 run.py multi-fix --dry-run
python3 run.py multi-fix

# 步驟 3：第二階段方案 A 分類搬移（自動原位保留 Ref-Lock 樂器）
python3 run.py multi-organize --dry-run
python3 run.py multi-organize

# 選配：一鍵還原第二階段資料夾搬移
python3 run.py multi-rollback --dry-run
python3 run.py multi-rollback
```

> **安全提示**：`multi-fix` 預設略過 Ref-Lock 樂器的峰值修復（`skip_ref_locked_clip = true`）。若確認要就地修正已被專案引用的爆音檔，請額外加上 `--include-ref-locked-clip`。

---

### 4.4 Grainer 顆粒合成樣本策展

對來源樣本庫與 `User/Recordings/` 維持**嚴格唯讀**，透過輕量 DSP 評分（立體聲加分、3–18 秒黃金長度、低靜音有效比例、低峰值因數平滑度）挑選最適合顆粒掃描的音色；過長音檔自動截取能量最精華的 14 秒視窗，並以多執行緒 `ThreadPoolExecutor` 呼叫 `ffmpeg` 並發轉檔為 **48 kHz / 24-bit PCM / `-1.0 dBFS` / 8 ms 淡入淡出**。

內建「關鍵字＋DSP 自動探索備援機制」，適用任何使用者的自訂音色庫結構。

```bash
# 步驟 1：唯讀預覽 DSP 評分與各分類入選數量
python3 run.py grainer-curate --dry-run

# 步驟 2：正式並發轉檔輸出至 User/Single Samples/
python3 run.py grainer-curate
```

---

### 4.5 Single Player 與 OS 1.5 Stretcher 策展

在 `User/Single Samples/` 自動建構：
- `1-Drum hits/`：精選 48 kHz / 16-bit Mono 單發鼓組。
- `2-Tonal/Leads/`：自動優先挑選 C 基準音（加 `C_` 前綴）的 48 kHz / 24-bit 乾聲合成器單音。
- `2-Tonal/Basses/`：先備份既有 Basses，將單發正規化為 48 kHz，並將其中的 Bass Loop 遷移至 `5-Loops/3-Bass-Acid/`（超過 16 秒者精準裁切 8 秒）。
- `5-Loops/`：自動將 BPM 與調性置於檔名最前（如 `128_Cm ...wav`），且**絕不裁切頭尾靜音**，確保 OS 1.5 Stretcher 維持精準小節長度。

內建跨目錄 SHA-256 去重，絕不與 `grainer-curate` 重複寫入相同音檔。

```bash
# 步驟 1：唯讀預覽策展清單與 Basses 遷移計畫
python3 run.py single-curate --dry-run

# 步驟 2：正式並發轉檔與整理（執行前自動備份既有 Basses）
python3 run.py single-curate
```

---

### 4.6 全 SD 卡幽靈檔清理與安全退出

採用高速 `os.scandir` 遍歷（正常音檔完全不觸發 `stat()`），迅速找出並清理 macOS `._*` AppleDouble、`.DS_Store` 與 `__MACOSX/` 目錄，清理後自動複驗歸零。

```bash
# 唯讀全卡健檢（顯示各幽靈檔數量、頂層分佈與實際磁碟配置空間）
python3 run.py clean-sd --all --dry-run

# 正式全卡清理（保留 .system/ 與 macOS 卷宗系統目錄）
python3 run.py clean-sd --all

# 僅清理 ._* 與 __MACOSX，保留 .DS_Store
python3 run.py clean-sd --all --keep-ds-store

# 全卡清理、複驗歸零、同步磁碟快取並安全退出 SD 卡（macOS diskutil）
python3 run.py clean-sd --all --eject

# 手動指定 SD 卡根目錄（免 config.toml 亦可獨立執行）
python3 run.py clean-sd --root /Volumes/TONVERK --dry-run
```

---

## 5. 桌面視窗版（PySide6 GUI Workbench）操作指南

啟動瑞士暗房風格（Swiss Darkroom）桌面工作台，以視覺化介面管理 Subtracks `.eldrum` 鼓組：

```bash
python3 app.py
# macOS 可直接在 Finder 雙擊 `Start Tonverk Sample Manager.command`
# （會自動優先偵測專案內 .venv / venv，再偵測 Homebrew / 系統 Python）
```

### 介面分頁與操作流程
1. **頂部控制列**：設定來源與輸出路徑、一鍵開啟或重載 `config.toml`，點擊 **掃描預覽 (Dry-Run)**（背景 `QThread` 執行，不卡頓介面）。
2. **參數設定列**：即時調整餘數策略、最少格數、四重訊號 Loop 過濾、WAV Hash 去重、依樂風分資料夾、路徑模式、覆寫保護策略與匯出後清理 `._*`。
3. **五大功能分頁**：
   - **Drum Kits 預覽與匯出**：樹狀勾選樂風／鼓類／單一 Kit，右側檢視 8 格時長／取樣率／位元深度與即時 `.eldrum` TOML 預覽，一鍵原子寫入匯出。
   - **樂風資料夾對應**：稽核每個樣本包與二層容器資料夾的歸類結果。
   - **Loops 已隔離**：逐筆試聽被隔離的 Loop 並檢視四重訊號判定依據。
   - **非鼓類 / 未分類**：試聽未歸類檔案，方便微調 `config.toml` 關鍵字。
   - **SD 卡 .eldrum 健檢**：一鍵檢查所有 `.eldrum` 斷鏈並清理 `._*` 幽靈檔。

### 快捷鍵與跨平台音訊試聽
| 快捷鍵 | 功能 |
| :--- | :--- |
| `1` – `8` | 立即試聽目前所選 Drum Kit 的第 1–8 格音色 |
| `Space` | 立即停止試聽 |

**跨平台零依賴試聽引擎**：
- **macOS**：`afplay`
- **Linux**：依序偵測 `paplay` → `aplay` → `ffplay`
- **Windows**：依序偵測 `ffplay` → 內建 `winsound`

---

## 6. 完整 CLI 指令參考與結束碼

執行方式：`python3 run.py <指令> [選項]` 或安裝後直接使用 `tonverk-mgr <指令> [選項]`。

### 全域旗標
| 旗標 | 說明 |
| :--- | :--- |
| `-h`, `--help` | 顯示總覽或指定子指令說明 |
| `-V`, `--version` | 印出 `tonverk-mgr 0.2.1` 並結束 |

### 子指令總表
| 指令 | 是否寫入磁碟 | 主要參數 |
| :--- | :---: | :--- |
| `init` | 寫入本機 `config.toml` | `-c/--config`, `--force` |
| `doctor` | 否 | `-c/--config` |
| `demo` | 建立本機沙盒目錄 | `--dir <路徑>`（預設 `./sandbox_tonverk`） |
| `inspect-genres` | 否 | `-c`, `--source` |
| `preview` | 否 | `-c`, `--source`, `--output`, `--genre`（可重複）, `--remainder`, `--min-partial`, `--path-mode`, `--prefix`, `--group-by-genre`/`--flat`, `--no-loop-filter`, `--no-dedup`, `--show-files`, `--show-unclassified`, `--show-sample-toml` |
| `scan` | 寫入本機 `catalog.json` | `-c`, `--source`, `--catalog` |
| `build` | 是（加 `--dry-run` 則否） | 同 `preview` 常用參數 + `--dry-run`, `--show-files`, `--save-catalog`, `--overwrite {backup,overwrite,skip}`, `--no-dot-clean` |
| `validate` | 否 | `-c`, `--output` |
| `clean-sd` | 是（加 `--dry-run` 則否） | `-c`, `--output`, `--all`, `--root <路徑>`, `--dry-run`, `--keep-ds-store`, `--eject` |
| `wt-audit` | 否 | `-c`, `--user-root`, `--wavetables-dir`, `--max-frames`, `--no-normalize`, `--no-raw-512`, `--show-files` |
| `wt-organize` | 是（加 `--dry-run` 則否） | 同 `wt-audit` + `--backup-root`, `--manifest`, `--dry-run`, `--no-cleanup-legacy`, `--no-dot-clean` |
| `wt-rollback` | 是（加 `--dry-run` 則否） | `-c`, `--manifest`, `--dry-run` |
| `multi-audit` | 否 | `-c`, `--user-root`, `--multi-dir`, `--show-issues` |
| `multi-fix` | 是（加 `--dry-run` 則否） | `-c`, `--user-root`, `--multi-dir`, `--dry-run`, `--no-ascii`, `--no-clip`, `--include-ref-locked-clip`, `--no-dot-clean` |
| `multi-organize` | 是（加 `--dry-run` 則否） | `-c`, `--user-root`, `--multi-dir`, `--dry-run`, `--no-dot-clean` |
| `multi-rollback` | 是（加 `--dry-run` 則否） | `-c`, `--dry-run` |
| `grainer-curate` | 是（加 `--dry-run` 則否） | `-c`, `--dry-run`, `--no-dot-clean` |
| `single-curate` | 是（加 `--dry-run` 則否） | `-c`, `--dry-run`, `--no-dot-clean` |

### 標準結束碼（Exit Codes）
| 結束碼 | 意義 |
| :---: | :--- |
| `0` | 成功完成（健檢無斷鏈或清理複驗歸零） |
| `1` | 執行期錯誤、設定檔缺失、SD 卡未掛載或缺少外部工具（`ffmpeg`） |
| `2` | 驗證未通過（`validate` 發現斷鏈／解析錯，或 `clean-sd` 仍有殘留檔／權限錯誤） |

---

## 7. `config.toml` 設定檔完整參考

請複製 [config.example.toml](../config.example.toml) 為 `config.toml`（或執行 `python3 run.py init`）。相對路徑一律相對於 `config.toml` 所在目錄解析。

| 區段 | 鍵名 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- |
| `[paths]` | `source_root` | `/Volumes/TONVERK/Samples` | 唯讀原始樣本庫根目錄 |
| | `output_dir` | `/Volumes/TONVERK/User/Drum Sets` | `.eldrum` 輸出目錄 |
| | `catalog_file` | `./output/catalog.json` | JSON 掃描索引檔 |
| `[scan]` | `extensions` / `recursive` / `ignore_hidden` / `ignore_dirs` | `[".wav"]`, `true`, `true`, `["__MACOSX", ".git", ".Trash"]` | 掃描副檔名與略過規則 |
| `[genre]` | `exclude_folders` | `["AMBIENCE", "BASS", ...]` | 不納入鼓組打包的頂層資料夾 |
| | `container_folders` | `["Drum Sample"]` | 以第二層子資料夾名稱作為樂風 |
| | `strip_suffix_words` | `["Pack", "Kit", "Vol", ...]` | 萃取樂風時自動剝除的後綴字 |
| | `[genre.overrides]` / `[genre.aliases]` | `{}` | 精確覆寫與不分大小寫別名合併 |
| `[audio]` | `filter_loops` / `deduplicate` / `enable_envelope_analysis` | `true` / `true` / `true` | Loop 過濾、去重與包絡分析開關 |
| | `default_max_oneshot_sec` / `cymbal_max_oneshot_sec` | `2.5` / `6.5` | 一般鼓組與鈸類動態時長上限 |
| `[drum_classification]` | `check_subfolders` / `word_boundary` / `rules` | `true` / `true` / 9 類規則 | 鼓音色關鍵字分類引擎設定 |
| `[packing]` | `slots_per_kit` / `remainder_policy` / `min_samples_for_partial` / `kit_name_template` | `8` / `"include"` / `1` / `"{genre} {drum_type}-{index:02d}"` | 打包格數、餘數與命名規則 |
| `[tonverk]` | `file_extension` / `group_output_by_genre` / `path_mode` / `sample_path_prefix` / `overwrite_policy` / `clean_appledouble` / `slots` | `.eldrum`, `true`, `relative_to_output`, `../../../Samples`, `backup`, `true`, MIDI 60–72 | `.eldrum` 匯出格式與保護機制 |
| `[wavetables]` | `user_root`, `wavetables_dir`, `backup_root`, `manifest_file`, `normalize`, `max_frames`, `target_sample_rate`, `include_raw_512`, `cleanup_legacy`, `extra_protected_dirs` | 見範本 | Wavefinder 波表整理與 Ref-Lock 設定 |
| `[multisample]` | `user_root`, `multi_dir`, `backup_root`, `fix_manifest_file`, `migration_manifest_file`, `clip_threshold`, `large_mb_threshold`, `skip_ref_locked_clip` | 見範本 | Multi Player 健檢門檻與修復設定 |
| `[grainer]` | `user_root`, `source_library_root`, `single_samples_dir`, `manifest_file` | 見範本 | Grainer 策展路徑 |
| `[singles]` | `source_library_root`, `single_samples_dir`, `backup_root`, `manifest_file` | 見範本 | Single Player / Stretcher 策展路徑 |

---

## 8. 核心 DSP、MIR 與安全機制原理解析

- **Ref-Lock 專案依賴鎖定**：在搬移或清理 `Wavetables/` 與 `Multi-sampled Instruments/` 舊目錄前，先掃描 `User/Projects/*.sst` 與 `User/Presets/*.tvpst`（同時比對 NFC、NFD 與壓縮區塊前綴），凡是被任何專案引用的路徑一律原位鎖定不動。
- **無 SRC 波表正規化**：波表是以「單週期精確取樣數（2048 或 512）」進行相位索引，若進行時間軸重採樣會破壞週期邊界導致爆音與走音。本工具僅更新 WAV Header 為 `48000 Hz`，對超過 64 幀的波表採用保留首尾端點的均勻抽幀（`round(i * (N-1) / (M-1))`，不做跨幀平均）、逐幀去除 DC Offset、剝離 `clm ` chunk 並將峰值安全限幅於 `0.999`。
- **四重訊號＋包絡自相關 MIR Loop 偵測**：結合（1）資料夾／檔名／BPM 語意、（2）WAV `acid` 與 `smpl` Loop Chunk、（3）音色類別動態時長上限，以及（4）32 視窗輕量 PCM/float RMS 包絡線的多峰值計數與正規化自相關週期性偵測；支援 16/24/32-bit PCM、`WAVE_FORMAT_EXTENSIBLE` 與 32-bit float，全程零外部依賴。
- **自適應母帶級 FFmpeg 重取樣**：執行期自動偵測 `ffmpeg` 是否編譯 `--enable-libsoxr`——支援時自動啟用 `soxr`（`precision=28`）處理 44.1→48 kHz 非整數比轉換，否則無縫降級至高階 `swr`（`filter_size=64:phase_shift=10:cutoff=0.98`）；16-bit 輸出自動施加 `triangular_hp` TPDF 抖動。
- **exFAT 原子寫入安全**：所有 `.eldrum` 與正規化波表皆採用「同目錄暫存檔 ＋ `flush()` ＋ `os.fsync()` ＋ `safe_replace()`（含 Windows 防毒／檔案總管鎖定指數退避重試）」，大幅降低外接 SD 卡寫入中斷毀損風險。

---

## 9. 常見問題排解與災難回復指南

| 問題現象 | 原因 | 解法 |
| :--- | :--- | :--- |
| `Missing config.toml` | 首次執行尚未建立設定檔 | 執行 `python3 run.py init`（或 `cp config.example.toml config.toml`） |
| `Source directory not found` | SD 卡未掛載或磁碟機代號不符 | 確認 SD 卡已插入，跑 `python3 run.py doctor` 並更新 `config.toml` |
| `Cannot compute relative path across different drives` | Windows 下跨磁碟機計算相對路徑 | 改用 `--path-mode prefix_override --prefix "../../../Samples"` 或直接輸出至同一張 SD 卡 |
| `ffmpeg is required` | 執行 `grainer-curate` / `single-curate` 時未安裝 FFmpeg | 安裝 FFmpeg（`brew install ffmpeg` / `winget install Gyan.FFmpeg` / `sudo apt install ffmpeg`） |
| `PySide6 is required for the Desktop GUI` | 啟動 `app.py` 時未安裝 GUI 套件 | 執行 `pip install ".[gui]"`（CLI 完全不需要任何套件） |
| Tonverk 螢幕出現滿滿 `._檔名.wav` | macOS Finder 在 exFAT 產生 AppleDouble 幽靈檔 | 拔卡前執行 `python3 run.py clean-sd --all --eject` |
| 想復原 `wt-organize` 或 `multi-organize` | 希望回到整理前目錄結構 | 執行 `python3 run.py wt-rollback` 或 `python3 run.py multi-rollback`（建議先加 `--dry-run` 預覽） |
