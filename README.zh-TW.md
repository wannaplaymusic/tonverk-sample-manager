# Tonverk Sample Manager

🌐 [English](README.md) | **繁體中文** | [日本語](README.ja.md) | 📖 **[完整操作手冊 (繁中)](docs/USER_MANUAL.zh-TW.md)** | 📖 **[User Manual (EN)](docs/USER_MANUAL.md)** | 📖 **[日本語マニュアル](docs/USER_MANUAL.ja.md)**

[![CI](https://github.com/wannaplaymusic/tonverk-sample-manager/actions/workflows/ci.yml/badge.svg)](https://github.com/wannaplaymusic/tonverk-sample-manager/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![CLI: Zero Dependencies](https://img.shields.io/badge/CLI-zero%20dependencies-brightgreen.svg)](pyproject.toml)
[![Tonverk OS](https://img.shields.io/badge/Tonverk%20OS-1.3%20%E2%80%93%201.5.2%2B-E6482E.svg)](#各機台支援矩陣)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**專為 Elektron Tonverk（OS 1.3 – OS 1.5+）打造的本機離線、零依賴 Python 3.11+ CLI 與 PySide6 視窗樣本管理工具——整理 SD 卡同時守護現有專案零斷鏈。**

起心動念來自實際踩過的硬體真坑：macOS 留下滿坑 `._*` 幽靈檔、macOS NFD 與 Tonverk Linux NFC 導致 `.elmulti` 找不到音檔、256 幀 Serum 波表體積過大、硬體 8×512 Raw 波表缺 `_wt512r` 音高飆升兩個八度，以及上千顆鼓音色手動打包 `.eldrum` 的繁瑣工作。

> [!WARNING]
> **SD 卡安全與法律免責聲明**
> - **執行任何寫入前，請務必對整張 Tonverk SD 卡進行完整離線備份**（特別是 `User/Projects/`）。
> - **所有異動操作一律先跑 `--dry-run` 預覽**。即使本工具內建 `Ref-Lock` 專案相依性掃描、自動本機冷備份（`./backups/`）與 JSON 回滾清單，本軟體仍依 [MIT License](LICENSE) 以 **「現狀（AS IS）」** 提供，作者不對任何資料遺失或硬體異常承擔責任。
> - **非官方與商標聲明**：本專案為獨立開源社群工具，**與 Elektron Music Machines MAV AB 或文中提及之任何硬體／軟體廠商均無關聯、授權或背書**（包含 Elektron、Tonverk、Wavefinder、Waveswarmer、Digitone、Syntakt、Arturia MiniFreak、Intellijel Shapeshifter、Xfer Serum、Roland 等），所有商標歸原權利人所有。**本倉庫僅開源軟體程式碼，不包含亦不散佈任何音色樣本檔（無論商業或個人素材）。**

---

## 生態互補定位（與 Overlook / elmconv / Modwerk 協同）

| 社群工具 | 主要職責 | 與 Tonverk Sample Manager 的互補關係 |
| :--- | :--- | :--- |
| **Overlook for Tonverk** | 視覺化將鼓組、樂器與波表寫入 SD 卡 | 寫入前後搭配我們做 `clean-sd --all`、Wavefinder 無 SRC 降幀與 `.eldrum` 斷鏈驗收 |
| **elmconv** | EXS24 / SFZ 轉換為 `.elmulti` 多重取樣 | 轉換後搭配我們做 `multi-audit`（OS 1.5.2 RAM 排行＋NFD/爆音檢查）與支援多 WAV 的 `multi-fix` |
| **Modwerk** | 社群硬體／進階生態延伸 | 零衝突正交：本工具僅操作標準 `User/` 目錄，嚴格保留 `.system/` 與 `Elektron/` |
| **Tonverk Sample Manager** | **SD 卡健康守門員＆清道夫** | 30 秒零風險沙盒（`demo`）、全卡幽靈檔清理＋安全退出、Ref-Lock 防斷鏈、`--json` 健檢輸出 |

---

## 核心痛點對照（整理前 vs. 整理後）

| Tonverk 實機痛點 | 整理前 | 使用 Tonverk Sample Manager 後 |
| :--- | :--- | :--- |
| **自製 `.elmulti` 無法載入** | macOS exFAT 將 `Å`/`Ä`/`Ö` 存成 NFD 分解碼，`.elmulti` 寫 NFC → Linux 報「找不到 WAV」 | `multi-audit` / `multi-fix` 自動揪出並轉純 ASCII，同時對現行 `Projects/*.sst` 執行 **Ref-Lock** 保護 |
| **Auto Sampler 32-bit 爆音** | 部分錄音峰值飆破 `+6～+10 dBFS`，進 Delay/Reverb 容易炸音 | 等樣本數線性縮放至 `-1.0 dBFS`（**零改變總取樣數與 `trim-start`/`trim-end`**） |
| **Wavefinder 波表陷阱** | Serum 256 幀多佔 4 倍空間；8×512 Raw 波表缺 `_wt512r` 會**高兩個八度** | **無 SRC 重採樣**轉為 ≤64 幀 / 48 kHz Header / 32-bit float / 去 `clm ` & DC Offset ＋自動補 `_wt512r` |
| **海量零散鼓組 WAV** | 手動製作 8 格 Subtracks `.eldrum` 耗時，Loop 混入 One-Shot | 四重訊號濾除 Loop ＋ SHA-256 去重 → 自動產出 `.eldrum` 並驗證連結健康度 |
| **macOS exFAT 幽靈檔** | Finder 殘留數百個 `._*` 干擾硬體瀏覽 | 自動刪除 `.DS_Store` 並執行 `dot_clean -m`（Win/Linux 自動改以原生刪除） |

---

## 各機台支援矩陣

| Tonverk 機台 | CLI 支援 | 桌面 GUI (`app.py`) | 作業系統 | 額外依賴 |
| :--- | :---: | :---: | :--- | :--- |
| **Subtracks（`.eldrum` 鼓組）** | ✅ 完整 | ✅ 完整（EN/繁中切換＋1–8 試聽＋全卡幽靈檔清理*） | macOS / Windows / Linux | 無（GUI 選配 `PySide6` LGPLv3） |
| **Wavefinder / Waveswarmer** | ✅ 完整 (`--json`) | ✅ 唯讀 SD 健康儀表盤＋複製 CLI | macOS / Windows / Linux | 無（純 Python 標準庫） |
| **Multi Player（`.elmulti`）** | ✅ 完整 (`--json`) | ✅ 唯讀 RAM 佔用與問題儀表盤＋複製 CLI | macOS / Windows / Linux | 無（純 Python 標準庫） |
| **Grainer 顆粒合成** | ✅ 完整 | 🗺️ 僅 CLI | macOS / Windows / Linux | `ffmpeg`（外部 CLI） |
| **Single Player & OS 1.5 Stretcher** | ✅ 完整 (`single-rollback`) | 🗺️ 僅 CLI | macOS / Windows / Linux | `ffmpeg`（外部 CLI） |

*\*v0.3.0 起 CLI 與 GUI 預設為英文介面以利國際社群使用；CLI 可加 `--lang zh-TW` 或設定 `TONVERK_LANG=zh-TW` 切換繁中，GUI 右上角可即時切換 `EN / 繁體中文`。支援外部 [`profiles/*.toml`](profiles/README.md) 擴充規則。完整操作流程請見 [完整使用說明與操作手冊](docs/USER_MANUAL.zh-TW.md)。*

---

## 30 秒零風險體驗

還沒插 SD 卡？直接用內建的零依賴合成沙盒試跑（會自動在 `./sandbox_tonverk/` 建立迷你虛擬 SD 卡）：

```bash
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager

# 啟動零相依「本機 Web 工作台」（100% 離線，自動開瀏覽器，含 EN / 繁中 / 日語 與 24/32-bit 試聽）
python3 run.py web

# 或直接用 CLI 跑虛擬沙盒體驗（不需插入真實 SD 卡）
python3 run.py demo
```

> **不想裝 Python？** 可直接從 [GitHub Releases](https://github.com/wannaplaymusic/tonverk-sample-manager/releases) 下載 macOS / Windows / Linux 獨立壓縮包（已內嵌 `ffmpeg`），解壓雙擊即可在瀏覽器使用完整 5 大機台功能。

已插入 Tonverk SD 卡？建議先跑以下**完全唯讀**的三步體檢：

```bash
# 1. 自動偵測已掛載的 Tonverk SD 卡並產生 config.toml
python3 run.py init

# 2. 檢查 Python、設定檔、SD 卡掛載、ffmpeg 與 PySide6 狀態
python3 run.py doctor

# 3. 唯讀健檢與預覽（100% 不寫入任何檔案）
python3 run.py multi-audit
python3 run.py wt-audit
python3 run.py preview
```

---

## 常用指令總覽

### 第一步：唯讀 Dry-Run 預覽（不寫入 SD 卡）

```bash
# Subtracks 鼓組
python3 run.py inspect-genres
python3 run.py preview --genre "Dub Techno" --show-files --show-sample-toml
python3 run.py build --dry-run

# Wavefinder / Waveswarmer 波表
python3 run.py wt-audit --show-files
python3 run.py wt-organize --dry-run

# Multi Player 多重取樣樂器
python3 run.py multi-audit --show-issues
python3 run.py multi-fix --dry-run
python3 run.py multi-organize --dry-run

# Grainer 與 Single Player / Stretcher（內建通用關鍵字＋DSP 自動探索，適用任意樣本庫）
python3 run.py grainer-curate --dry-run
python3 run.py single-curate --dry-run
```

### 第二步：確認預覽無誤後正式寫入（含本機冷備份與回滾）

```bash
# 產出 .eldrum 鼓組並檢驗相對路徑
python3 run.py build --save-catalog
python3 run.py validate

# 波表正規化與分類（支援一鍵回滾）
python3 run.py wt-organize
python3 run.py wt-rollback --dry-run

# Multi Player 急救修復與分類整理（自動 Ref-Lock 保護現行專案）
python3 run.py multi-fix
python3 run.py multi-organize
python3 run.py multi-rollback --dry-run

# Grainer 與 Single Player / Stretcher 策展與 48 kHz 正規化
python3 run.py grainer-curate
python3 run.py single-curate

# 清理 macOS ._* / .DS_Store / __MACOSX 幽靈檔（單目錄或整張 SD 卡）
python3 run.py clean-sd                   # 清理 Drum Sets 輸出目錄
python3 run.py clean-sd --all --dry-run   # 唯讀全 SD 卡幽靈檔健檢
python3 run.py clean-sd --all             # 清理整張 SD 卡（保留 .system/）並複驗歸零
python3 run.py clean-sd --all --eject     # 全卡清理、複驗歸零並安全退出 SD 卡
```

### 啟動桌面視窗版（選配，需安裝 PySide6）

```bash
pip install ".[gui]"
python3 app.py
# macOS 可直接在 Finder 雙擊 `Start Tonverk Sample Manager.command`
```

---

## 執行單元測試

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## 授權條款

採 **MIT License** 開源，詳見 [LICENSE](LICENSE)。歡迎透過 Issue 或 PR 共同完善 Tonverk 硬體社群生態（參閱 [CONTRIBUTING.md](CONTRIBUTING.md)）。
