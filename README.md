# Tonverk Sample Manager

**All-in-one, zero-dependency Python 3.11+ CLI & PySide6 Desktop Manager for the Elektron Tonverk (OS 1.3 – OS 1.5+).**

Built for real hardware SD card workflows with **project reference protection (Ref-Lock)**, **local cold backups**, **JSON migration manifests with one-click rollback**, and automatic **macOS AppleDouble (`._*`) cleanup**.

[English](#features) · [繁體中文說明](#繁體中文說明)

---

## Features

Covers all five major sample-based machines on the **Elektron Tonverk**:

| Tonverk Machine | Module & CLI Commands | What It Does |
| :--- | :--- | :--- |
| **Subtracks (Drum Sets)** | `preview`, `inspect-genres`, `build`, `validate`, `clean-sd` + Desktop GUI (`app.py`) | Scans sample packs, filters loops vs. one-shots (4-signal envelope + ACID/SMPL + duration detector), deduplicates by SHA-256, packs into 8-slot `.eldrum` Drum Kits with accurate relative paths, and validates links on SD card. |
| **Wavefinder / Waveswarmer** | `wt-audit`, `wt-organize`, `wt-rollback` | Validates Tonverk wavetable specs (Mono, power-of-two frames `64..4096`, `2..64` frames), catches missing `_wt512r` suffixes (e.g., Intellijel Shapeshifter Raw 8×512 banks), normalizes 256-frame Serum tables to **64 frames / 48 kHz header (ZERO time-axis SRC) / 32-bit float / stripped `clm ` / per-frame DC offset removal**, and organizes into a Timbre-First numbered tree (`00-User`..`10-Raw-512`) with OLED-friendly short names. |
| **Multi Player (`.elmulti`)** | `multi-audit`, `multi-fix`, `multi-organize`, `multi-rollback` | Detects **macOS NFD vs. Tonverk Linux NFC Unicode filename mismatches** (e.g., `EÅ` / `EÅ`), risky symbols (`%`), 32-bit float clipping (>1.05), oversized WAVs, and `trim-end` bounds. Safely repairs names & rescales clipped 32-bit float WAVs losslessly to `-1.0 dBFS` **without shifting sample counts or `trim-start`/`trim-end`**, while Ref-Locking instruments referenced by active `User/Projects/*.sst`. |
| **Grainer** | `grainer-curate` | Reads raw sample libraries **strictly read-only**, DSP-scores candidates (stereo width, 3–18s golden length, low silence ratio, sustained envelope), slices long recordings to their richest highlight segment, and transcodes via `ffmpeg` to **48 kHz / 24-bit PCM / -1.0 dBFS / 8ms anti-click fades** into `User/Single Samples/`. |
| **Single Player & OS 1.5 Stretcher** | `single-curate` | Populates `1-Drum hits/` (Top Selects, 48 kHz / 16-bit Mono), `2-Tonal/Leads/` (auto-selects C-root patches with `C_` prefix), and `5-Loops/` (BPM & Key prefixed for OS 1.5 Stretcher), normalizes existing `2-Tonal/Basses/` to 48 kHz, and relocates/slices long bass loops—all with cross-directory SHA-256 deduplication. |

---

## Safety Guarantees

- **Project Reference Protection (`Ref-Lock`)**: Scans `/Volumes/TONVERK/User/Projects` (`.sst`) and `Presets` (`.tvpst`) before moving or modifying files so existing tracks never lose samples.
- **Read-Only Source Libraries**: `grainer-curate` and `single-curate` never mutate your raw sample archive.
- **Cold Backups & Rollback**: Destructive or in-place operations automatically back up original files to `./backups/` with SHA-256 verification and record manifests in `./output/`.
- **macOS exFAT Hygiene**: Automatically strips `.DS_Store` and runs `dot_clean -m` to eliminate `._*` ghost files that clutter Elektron hardware browsers.

---

## Quick Start

### Requirements
- **Python 3.11+** (zero external Python dependencies for the CLI!)
- Optional: **`ffmpeg`** on `PATH` (for `grainer-curate` and `single-curate` 48 kHz high-quality resampling)
- Optional: **`PySide6`** (only if launching the visual Desktop GUI `app.py`)

### 1. Setup Configuration
```bash
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager
cp config.example.toml config.toml
```
Edit `config.toml` to match your Tonverk SD card paths (e.g. `/Volumes/TONVERK/...`).

### 2. CLI Commands (Always start with `--dry-run`)

```bash
# --- Subtracks Drum Kits (.eldrum) ---
python3 run.py inspect-genres
python3 run.py preview --genre "Dub Techno" --show-files --show-sample-toml
python3 run.py build --dry-run
python3 run.py build --save-catalog
python3 run.py validate

# --- Wavefinder / Waveswarmer Wavetables ---
python3 run.py wt-audit --show-files
python3 run.py wt-organize --dry-run
python3 run.py wt-organize
python3 run.py wt-rollback --dry-run

# --- Multi Player (.elmulti) ---
python3 run.py multi-audit
python3 run.py multi-fix --dry-run
python3 run.py multi-fix
python3 run.py multi-organize --dry-run
python3 run.py multi-organize
python3 run.py multi-rollback --dry-run

# --- Grainer & Single Player / Stretcher ---
python3 run.py grainer-curate --dry-run
python3 run.py grainer-curate
python3 run.py single-curate --dry-run
python3 run.py single-curate

# --- Clean macOS ._* ghost files ---
python3 run.py clean-sd
```

### 3. Desktop GUI (Optional, requires PySide6)
```bash
pip3 install PySide6
python3 app.py
# Or double-click `Start Tonverk Sample Manager.command` on macOS
```

### 4. Run Unit Tests
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

---

## Project Structure

```text
tonverk-sample-manager/
├── config.example.toml               # Template config (copy to config.toml)
├── pyproject.toml                    # Zero-dependency Python 3.11+ package spec
├── run.py                            # Standalone CLI entry point
├── app.py                            # PySide6 visual desktop app entry point
├── Start Tonverk Sample Manager.command  # macOS Finder launcher for GUI
├── src/tonverk_manager/
│   ├── cli.py                        # Unified CLI for all 5 Tonverk machines
│   ├── config.py                     # TOML configuration loader
│   ├── scanner.py / classifier.py / packer.py / audio_meta.py / validator.py
│   ├── exporters/                    # Tonverk .eldrum TOML exporter
│   ├── gui/                          # PySide6 desktop GUI
│   ├── wavetables/                   # Wavefinder spec parser, no-SRC normalizer, Ref-Lock organizer
│   ├── multisample/                  # .elmulti Unicode/clipping auditor, lossless fixer & organizer
│   ├── grainer/                      # DSP-scored Grainer curator & 48kHz/24-bit transcoder
│   └── singles/                      # Single Player & OS 1.5 Stretcher curator + Basses normalizer
└── tests/                            # 14 unit tests covering every pipeline
```

---

## 繁體中文說明

**Tonverk Sample Manager** 是專為 **Elektron Tonverk（OS 1.3 – OS 1.5+）** 打造的全方位樣本管理系統（CLI 零外部依賴，僅需 Python 3.11+；選配 `ffmpeg` 與 `PySide6` 視窗版）。

### 核心功能總覽
1. **Subtracks Drum Sets (`.eldrum`)**：四重訊號精準濾除 Loop、SHA-256 去重、依樂風與鼓種自動 8 格分包、產出相對路徑精準的 `.eldrum` 並提供連結健康檢查與視覺化試聽 App。
2. **Wavefinder / Waveswarmer 波表管理 (`wt-audit` / `wt-organize` / `wt-rollback`)**：
   - 自動偵測缺 `_wt512r` 後綴的硬體波表（如 Intellijel Shapeshifter Raw 8×512，防止音高錯升兩八度）。
   - **無 SRC 重採樣**批次正規化為原廠規格（≤64 frames 端點保留均勻抽幀 / 48 kHz Header / 32-bit float Mono / 去 `clm ` chunk & 每幀 DC Offset），並以 Timbre-First 編號分類（`00-User`～`10-Raw-512`）與窄螢幕短檔名淨化。
3. **Multi Player 多重取樣健檢與修復 (`multi-audit` / `multi-fix` / `multi-organize`)**：
   - 精準揪出 **macOS NFD vs Tonverk Linux NFC Unicode 編碼斷鏈**（如 `EÅ`）、高風險符號（`%`）、32-bit float 峰值爆表與超大單檔。
   - 支援**等樣本數 -1.0 dBFS 無損峰值修復**（零破壞 `trim-start`/`trim-end`），並自動掃描 `Projects/*.sst` 執行 **Ref-Lock 防斷鏈保護**。
4. **Grainer 顆粒素材策展 (`grainer-curate`)**：對原始素材庫保持**唯讀**，依立體聲、黃金 3–18 秒、低靜音占比與平緩包絡進行 DSP 評分精選，轉為 **48 kHz / 24-bit PCM / -1.0 dBFS** 匯入 `User/Single Samples/`。
5. **Single Player & OS 1.5 Stretcher 策展 (`single-curate`)**：補齊 `1-Drum hits/` 單軌核心鼓、`2-Tonal/Leads/`（自動抓取 C 根音並標註 `C_`）、`5-Loops/`（BPM／調性置頂直通 Stretcher），並標準化既有 `2-Tonal/Basses/`。

### 安全使用步驟
1. 複製設定範本：`cp config.example.toml config.toml`，依你的 SD 卡實際路徑修改。
2. 所有指令均建議先加 `--dry-run` 預覽異動清單，再正式執行。
3. 正式寫入前系統會自動於本機 `./backups/` 建立冷備份並寫入 `./output/*_manifest.json`（支援 `wt-rollback` / `multi-rollback` 一鍵還原），完成後自動執行 macOS `dot_clean -m` 清理 `._*` 幽靈檔。

---

## License

MIT License — see [LICENSE](LICENSE).
