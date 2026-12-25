# Tonverk Sample Manager — Complete User Guide & Operations Manual

🌐 **English** | [繁體中文操作手冊](USER_MANUAL.zh-TW.md) | [Back to README](../README.md)

> **Version**: `v0.2.1` · **Target Hardware**: Elektron Tonverk (OS 1.3 – OS 1.5 / 1.6+)  
> **Runtime**: Python 3.11 – 3.14 (Zero external dependencies for CLI; optional `PySide6` for Desktop GUI; optional `ffmpeg` for Grainer / Single Player transcoding)

---

## Table of Contents

1. [Safety Protocol & Golden Rules](#1-safety-protocol--golden-rules)
2. [Quickstart Tutorial (Tutorials)](#2-quickstart-tutorial)
3. [Tonverk SD Card Architecture & Folder Map](#3-tonverk-sd-card-architecture--folder-map)
4. [Machine-by-Machine Operations Manual (How-To SOPs)](#4-machine-by-machine-operations-manual)
   - [4.1 Subtracks Drum Sets (`.eldrum`)](#41-subtracks-drum-sets-eldrum)
   - [4.2 Wavefinder & Waveswarmer Wavetables](#42-wavefinder--waveswarmer-wavetables)
   - [4.3 Multi Player (`.elmulti`) Audit, Repair & Organization](#43-multi-player-elmulti-audit-repair--organization)
   - [4.4 Grainer Granular Sample Curation](#44-grainer-granular-sample-curation)
   - [4.5 Single Player & OS 1.5 Stretcher Curation](#45-single-player--os-15-stretcher-curation)
   - [4.6 Full SD Card Ghost-File Cleanup & Safe Eject](#46-full-sd-card-ghost-file-cleanup--safe-eject)
5. [Desktop GUI Workbench Operations Guide](#5-desktop-gui-workbench-operations-guide)
6. [Complete CLI Reference & Exit Codes](#6-complete-cli-reference--exit-codes)
7. [Complete `config.toml` Reference](#7-complete-configtoml-reference)
8. [DSP, MIR & Safety Architecture (Explanation)](#8-dsp-mir--safety-architecture)
9. [Troubleshooting & Recovery Cookbook](#9-troubleshooting--recovery-cookbook)

---

## 1. Safety Protocol & Golden Rules

Before touching any real Elektron Tonverk SD card, follow these **four non-negotiable rules**:

1. **Full Offline Backup First**: Copy your entire SD card (especially `User/Projects/` and `User/Presets/`) to a local drive before your first write operation.
2. **Dry-Run Everything First**: Every state-modifying command supports `--dry-run` (or has a dedicated read-only `preview` / `audit` counterpart). Inspect the plan before writing.
3. **Never Modify `Elektron/` or `.system/`**: This tool strictly operates on `User/` and treats your raw sample library (`Samples/`) as **100% read-only**. `clean-sd --all` preserves `.system/` and root macOS volume folders (`.Spotlight-V100`, `.Trashes`, `.fseventsd`, `.TemporaryItems`).
4. **Always Clean & Safely Eject**: macOS writes `._*` AppleDouble and `.DS_Store` ghost files whenever Finder browses an exFAT SD card. Finish every session with `python3 run.py clean-sd --all --eject`.

---

## 2. Quickstart Tutorial

### 2.1 Installation & Prerequisites

```bash
# Clone the repository
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager

# Optional: install as an editable CLI command (`tonverk-mgr`)
pip install -e .

# Optional: install Desktop GUI support (PySide6)
pip install -e ".[gui]"
```

Optional external tool for `grainer-curate` and `single-curate` (48 kHz transcoding):
- **macOS**: `brew install ffmpeg`
- **Windows**: `winget install Gyan.FFmpeg`
- **Linux (Debian/Ubuntu)**: `sudo apt install ffmpeg`

### 2.2 Zero-Risk 30-Second Tryout (No SD Card Required)

Run the built-in synthetic sandbox generator to see every core pipeline in action without touching real hardware:

```bash
python3 run.py demo
```

This creates `./sandbox_tonverk/` with synthetic drum one-shots, a 128 BPM loop, a 256-frame Serum-style wavetable, and an NFD/NFC-broken `.elmulti` instrument, then runs read-only previews and audits. You may delete `./sandbox_tonverk/` anytime.

### 2.3 First-Time Real SD Card Setup (Read-Only)

1. Insert your Tonverk SD card (or mount Tonverk in USB Disk Mode).
2. Auto-detect the SD card and generate `config.toml`:
   ```bash
   python3 run.py init
   ```
   *(Use `--force` to overwrite an existing `config.toml`.)*
3. Verify your environment, Python version, FFmpeg (`libsoxr` vs `swr`), PySide6, and SD card paths:
   ```bash
   python3 run.py doctor
   ```
4. Run read-only health checks:
   ```bash
   python3 run.py multi-audit --show-issues
   python3 run.py wt-audit
   python3 run.py preview
   ```

> **Windows Note**: Open `config.toml` and verify drive-letter paths (e.g., `source_root = "E:/Samples"`, `user_root = "E:/User"`). Forward slashes work cleanly on Windows, macOS, and Linux.

---

## 3. Tonverk SD Card Architecture & Folder Map

Tonverk uses a global sample pool on a FAT32/exFAT SD card. Moving referenced files breaks projects—which is why this tool enforces **Ref-Lock** protection.

```text
/Volumes/TONVERK/                       # SD Card Root (or E:/ on Windows)
├── .system/                            # [UNTOUCHED] Active project state
├── Elektron/                           # [UNTOUCHED] Read-only Factory Library
├── Samples/                            # [READ-ONLY] Raw sample archive (source_root)
└── User/                               # [MANAGED BY TOOL]
    ├── Projects/                       # [READ-ONLY] Scanned for Ref-Lock dependencies (*.sst)
    ├── Presets/                        # [READ-ONLY] Scanned for Ref-Lock dependencies (*.tvpst)
    ├── Recordings/                     # [READ-ONLY] Source for Grainer 0-User Rec
    ├── Drum Sets/                      # Subtracks .eldrum kits (grouped by genre or flat)
    │   └── <Genre>/<Genre> <Drum>-01.eldrum
    ├── Wavetables/                     # Wavefinder / Waveswarmer numbered taxonomy
    │   ├── 00-User/                    # Reserved for OS 1.5 Wavetable Recorder
    │   ├── 01-Analog/
    │   ├── 02-Basics/
    │   ├── 03-FM-Metallic/
    │   ├── 04-Digital-LoFi/
    │   ├── 05-Spectral-Chill/
    │   ├── 06-Bass-Growl/
    │   ├── 07-Vocal-Formant/
    │   ├── 08-Instruments/ (1-Keys-Bass .. 4-Mallets-World)
    │   ├── 09-Chirp-FX-Mod/ (1-Chirp-Noise-FX, 2-Utility-LFO)
    │   └── 10-Raw-512/ (1-Synth-Basic .. 4-Utility-LFO, *_wt512r.wav)
    ├── Multi-sampled Instruments/      # Multi Player .elmulti (Scheme A taxonomy)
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

## 4. Machine-by-Machine Operations Manual

### 4.1 Subtracks Drum Sets (`.eldrum`)

Automatically scans your raw sample library, extracts musical genres, classifies drum hits (`Kick`, `Snare`, `Clap`, `Hat`, `Rim`, `Tom`, `Cymbal`, `Shaker`, `Perc`), filters out loops, deduplicates identical WAVs, packs 8 slots per kit, and writes valid `.eldrum` TOML files.

**Standard Operating Procedure:**

```bash
# Step 1: Verify how top-level folders map to normalized genres
python3 run.py inspect-genres

# Step 2: Dry-run preview (inspect kits, isolated loops, unclassified files, and sample TOML)
python3 run.py preview --show-sample-toml
python3 run.py preview --genre "Dub Techno" --show-files --show-unclassified

# Step 3: Build .eldrum files (default overwrite_policy="backup" preserves existing files in _backup/)
python3 run.py build --save-catalog

# Step 4: Validate every .eldrum relative sample link and check for ._* ghost files
python3 run.py validate
```

**Useful Flags:**
- `--genre "Dub Techno" --genre "Techno"`: Target specific genres only (much faster on large SD cards).
- `--remainder skip` or `--min-partial 4`: Skip partial kits under 8 slots (or below threshold).
- `--flat` vs `--group-by-genre`: Output flat in `Drum Sets/` or grouped into `<Genre>/` subfolders.
- `--path-mode prefix_override --prefix "../../../Samples"`: Use when building offline on a local drive before copying to the SD card.
- `--no-loop-filter` / `--no-dedup`: Disable loop filtering or hash deduplication.

---

### 4.2 Wavefinder & Waveswarmer Wavetables

Audits `User/` for valid wavetables, detects missing `_wt512r` suffixes, normalizes to Tonverk Factory specification (**≤64 frames, 48 kHz header without time-axis SRC, 32-bit IEEE float Mono, DC offset removed, `clm ` chunk stripped**), deduplicates by raw PCM SHA-256, and organizes into the `00-User`–`10-Raw-512` Timbre-First library while **Ref-Locking** project-referenced legacy folders.

**Standard Operating Procedure:**

```bash
# Step 1: Audit all wavetables and preview Ref-Lock protections & destination tree
python3 run.py wt-audit --show-files

# Step 2: Dry-run the full organization plan
python3 run.py wt-organize --dry-run

# Step 3: Execute (creates verified local cold backup in ./backups/wavetables_backup_<ts>/ first!)
python3 run.py wt-organize

# Optional: One-click rollback from local backup
python3 run.py wt-rollback --dry-run
python3 run.py wt-rollback
```

---

### 4.3 Multi Player (`.elmulti`) Audit, Repair & Organization

Solves the three biggest Multi Player hazards:
1. **macOS NFD vs. Linux NFC broken links** (e.g., `Å`, `Ä`, `Ö`) and risky symbols (`%`, `?`, `*`).
2. **32-bit float Auto-Sampler clipping** (`> 1.05` linear peak): losslessly rescales to `-1.0 dBFS` (`0.89125`) while preserving the **exact byte & frame count** so `trim-start`/`trim-end` markers never drift.
3. **Flat folder clutter**: organizes unreferenced instruments into Scheme A hardware/role folders while keeping Ref-Locked instruments in place.

**Standard Operating Procedure:**

```bash
# Step 1: Audit all .elmulti instruments and list every flagged issue
python3 run.py multi-audit --show-issues

# Step 2: Phase 1 — Preview & apply ASCII/Unicode and -1.0 dBFS peak repairs (backs up to ./backups/)
python3 run.py multi-fix --dry-run
python3 run.py multi-fix

# Step 3: Phase 2 — Preview & organize unreferenced instruments (Ref-Locked stay untouched)
python3 run.py multi-organize --dry-run
python3 run.py multi-organize

# Optional: Roll back Phase 2 folder moves
python3 run.py multi-rollback --dry-run
python3 run.py multi-rollback
```

> **Tip**: By default, `multi-fix` skips peak rescaling on Ref-Locked instruments (`skip_ref_locked_clip = true`). Pass `--include-ref-locked-clip` only if you intentionally want to rescale clipped Ref-Locked WAVs in place.

---

### 4.4 Grainer Granular Sample Curation

Scans your **read-only** sample library and `User/Recordings/`, scores candidates via lightweight DSP (stereo width bonus, 3–18s sweet spot, active non-silent ratio, crest factor for smooth sustain), extracts the highest-energy 14s highlight window for long files, and transcodes in parallel (`ThreadPoolExecutor`) via `ffmpeg` to **48 kHz / 24-bit PCM / `-1.0 dBFS` / 8 ms anti-click fades**.

Works automatically on **any** sample library via generic Keyword + DSP Auto-Discovery fallback.

```bash
# Step 1: Dry-run DSP scoring & selection preview
python3 run.py grainer-curate --dry-run

# Step 2: Execute parallel 48 kHz / 24-bit curation into User/Single Samples/
python3 run.py grainer-curate
```

---

### 4.5 Single Player & OS 1.5 Stretcher Curation

Populates `User/Single Samples/` with:
- `1-Drum hits/`: Top mono 16-bit 48 kHz selects (Kicks, Snares/Rims/Claps, Hats/Percs).
- `2-Tonal/Leads/`: C-root-tuned (`C_`-prefixed) 24-bit 48 kHz dry synth one-shots.
- `2-Tonal/Basses/`: Backs up and normalizes existing Basses to 48 kHz; relocates bass loops to `5-Loops/3-Bass-Acid/` (slicing loops >16s to 8s).
- `5-Loops/`: BPM & Key-prefixed loops (`128_Cm ...wav`) with **untouched start/end silence** so OS 1.5 Stretcher preserves exact bar length.

Cross-directory SHA-256 deduplication prevents duplicating files already curated by `grainer-curate`.

```bash
# Step 1: Dry-run curation & Basses relocation preview
python3 run.py single-curate --dry-run

# Step 2: Execute parallel transcoding & curation (backs up existing Basses first)
python3 run.py single-curate
```

---

### 4.6 Full SD Card Ghost-File Cleanup & Safe Eject

Uses fast `os.scandir` traversal (skips `stat()` on normal audio files) to find and remove macOS `._*` AppleDouble sidecars, `.DS_Store` files, and `__MACOSX/` folders, then re-scans to verify zero remain.

```bash
# Read-only full SD card audit (shows ghost counts, top folders, and allocated disk space)
python3 run.py clean-sd --all --dry-run

# Clean entire SD card (preserves .system/ and macOS volume metadata dirs)
python3 run.py clean-sd --all

# Clean ._* and __MACOSX only, keeping .DS_Store
python3 run.py clean-sd --all --keep-ds-store

# Clean entire SD card, verify 0 left, sync buffers, and safely eject (macOS diskutil)
python3 run.py clean-sd --all --eject

# Target a custom SD root path explicitly (works even without config.toml)
python3 run.py clean-sd --root /Volumes/TONVERK --dry-run
```

---

## 5. Desktop GUI Workbench Operations Guide

Launch the Swiss Darkroom PySide6 Desktop Workbench for interactive Subtracks Drum Kit management:

```bash
python3 app.py
# macOS Finder shortcut: double-click `Start Tonverk Sample Manager.command`
# (automatically detects project .venv/venv or global Homebrew/system Python with PySide6)
```

### Workspace Tabs & Workflow
1. **Top Control Bar**: Set `source_root` and `output_dir`, edit/reload `config.toml`, and click **掃描預覽 (Dry-Run)** (runs in background `ScanWorker` `QThread`).
2. **Options Strip**: Configure remainder policy, minimum partial size, 4-signal loop filter, SHA-256 dedup, genre folder grouping, path mode (`relative_to_output` vs `prefix_override`), overwrite policy (`backup` / `skip` / `overwrite`), and post-export `dot_clean`.
3. **5 Tabs**:
   - **Drum Kits 預覽與匯出**: Check/uncheck genres, drum types, or individual kits; inspect 8 slots with duration/sample-rate/bit-depth; view live generated `.eldrum` TOML; export selected kits atomically.
   - **樂風資料夾對應**: Audit how every pack and container subfolder mapped to normalized genres.
   - **Loops 已隔離**: Audition isolated loops and inspect the exact 4-signal detection reason.
   - **非鼓類 / 未分類**: Audition non-drum files to fine-tune `config.toml` keywords.
   - **SD 卡 .eldrum 健檢**: Run full link validation and one-click `._*` cleanup.

### Keyboard Shortcuts & Cross-Platform Audio Audition
| Shortcut | Action |
| :--- | :--- |
| `1` – `8` | Audition Slot 1–8 of the currently selected Drum Kit |
| `Space` | Stop audio audition immediately |

**Cross-Platform Audio Backend** (zero extra Python dependencies):
- **macOS**: `afplay`
- **Linux**: `paplay` → `aplay` → `ffplay`
- **Windows**: `ffplay` → built-in `winsound`

---

## 6. Complete CLI Reference & Exit Codes

Invocation: `python3 run.py <command> [options]` or `tonverk-mgr <command> [options]` (after `pip install -e .`).

### Global Flags
| Flag | Description |
| :--- | :--- |
| `-h`, `--help` | Show command summary or subcommand help |
| `-V`, `--version` | Print `tonverk-mgr 0.2.1` and exit |

### Command Matrix
| Command | Writes Disk? | Key Options |
| :--- | :---: | :--- |
| `init` | Local `config.toml` | `-c/--config`, `--force` |
| `doctor` | No | `-c/--config` |
| `demo` | Local sandbox dir | `--dir <path>` (default `./sandbox_tonverk`) |
| `inspect-genres` | No | `-c`, `--source` |
| `preview` | No | `-c`, `--source`, `--output`, `--genre` (repeatable), `--remainder`, `--min-partial`, `--path-mode`, `--prefix`, `--group-by-genre`/`--flat`, `--no-loop-filter`, `--no-dedup`, `--show-files`, `--show-unclassified`, `--show-sample-toml` |
| `scan` | Local `catalog.json` | `-c`, `--source`, `--catalog` |
| `build` | Yes (unless `--dry-run`) | All `preview` common flags + `--dry-run`, `--show-files`, `--save-catalog`, `--overwrite {backup,overwrite,skip}`, `--no-dot-clean` |
| `validate` | No | `-c`, `--output` |
| `clean-sd` | Yes (unless `--dry-run`) | `-c`, `--output`, `--all`, `--root <path>`, `--dry-run`, `--keep-ds-store`, `--eject` |
| `wt-audit` | No | `-c`, `--user-root`, `--wavetables-dir`, `--max-frames`, `--no-normalize`, `--no-raw-512`, `--show-files` |
| `wt-organize` | Yes (unless `--dry-run`) | All `wt-audit` flags + `--backup-root`, `--manifest`, `--dry-run`, `--no-cleanup-legacy`, `--no-dot-clean` |
| `wt-rollback` | Yes (unless `--dry-run`) | `-c`, `--manifest`, `--dry-run` |
| `multi-audit` | No | `-c`, `--user-root`, `--multi-dir`, `--show-issues` |
| `multi-fix` | Yes (unless `--dry-run`) | `-c`, `--user-root`, `--multi-dir`, `--dry-run`, `--no-ascii`, `--no-clip`, `--include-ref-locked-clip`, `--no-dot-clean` |
| `multi-organize` | Yes (unless `--dry-run`) | `-c`, `--user-root`, `--multi-dir`, `--dry-run`, `--no-dot-clean` |
| `multi-rollback` | Yes (unless `--dry-run`) | `-c`, `--dry-run` |
| `grainer-curate` | Yes (unless `--dry-run`) | `-c`, `--dry-run`, `--no-dot-clean` |
| `single-curate` | Yes (unless `--dry-run`) | `-c`, `--dry-run`, `--no-dot-clean` |

### Standard Exit Codes (`clig.dev`)
| Code | Meaning |
| :---: | :--- |
| `0` | Success (command completed cleanly; validation/cleanup verified healthy) |
| `1` | Runtime, configuration, missing path/SD card, or missing external dependency (`ffmpeg`) error |
| `2` | Audit/verification failure (`validate` found broken links/parse errors, or `clean-sd` found remaining ghost files/errors) |

---

## 7. Complete `config.toml` Reference

Copy [config.example.toml](../config.example.toml) to `config.toml` (or run `python3 run.py init`). Relative paths resolve relative to `config.toml`'s directory.

| Section | Key | Default | Description |
| :--- | :--- | :--- | :--- |
| `[paths]` | `source_root` | `/Volumes/TONVERK/Samples` | Read-only raw sample archive |
| | `output_dir` | `/Volumes/TONVERK/User/Drum Sets` | Target directory for `.eldrum` files |
| | `catalog_file` | `./output/catalog.json` | JSON sample index cache |
| `[scan]` | `extensions` | `[".wav"]` | Scanned audio extensions |
| | `recursive` | `true` | Recurse into pack subfolders |
| | `ignore_hidden` | `true` | Skip dot-files/folders |
| | `ignore_dirs` | `["__MACOSX", ".git", ".Trash"]` | Skipped directory names |
| `[genre]` | `exclude_folders` | `["AMBIENCE", "BASS", ...]` | Top-level folders excluded from Drum Kits |
| | `container_folders` | `["Drum Sample"]` | Expanded by 2nd-level subfolder names |
| | `strip_suffix_words` | `["Pack", "Kit", "Vol", ...]` | Suffixes stripped during genre normalization |
| | `[genre.overrides]` | `{}` | Exact folder-name → genre overrides |
| | `[genre.aliases]` | `{}` | Case-insensitive alias merges |
| `[audio]` | `filter_loops` | `true` | Enable 4-signal + autocorrelation loop filter |
| | `deduplicate` | `true` | Deduplicate identical WAVs per `(genre, drum_type)` |
| | `enable_envelope_analysis` | `true` | Enable Signal 4 PCM envelope & autocorrelation |
| | `default_max_oneshot_sec` | `2.5` | Soft duration bound for standard drums |
| | `cymbal_max_oneshot_sec` | `6.5` | Soft duration bound for long-decay Cymbals |
| `[drum_classification]` | `check_subfolders` | `true` | Fallback to subfolder name if filename has no keyword |
| | `word_boundary` | `true` | Non-letter boundaries (`ch` won't match `chord`) |
| | `[[drum_classification.rules]]` | 9 drum rules | Ordered `(category, keywords)` list |
| `[packing]` | `slots_per_kit` | `8` | Slots per `.eldrum` kit |
| | `remainder_policy` | `"include"` | `"include"` or `"skip"` |
| | `min_samples_for_partial` | `1` | Minimum samples to emit a partial kit |
| | `kit_name_template` | `"{genre} {drum_type}-{index:02d}"` | Naming template |
| `[tonverk]` | `file_extension` | `".eldrum"` | Output file extension |
| | `group_output_by_genre` | `true` | Create `<Genre>/` subfolders under `output_dir` |
| | `path_mode` | `"relative_to_output"` | `"relative_to_output"` or `"prefix_override"` |
| | `sample_path_prefix` | `"../../../Samples"` | Prefix used in `prefix_override` mode |
| | `overwrite_policy` | `"backup"` | `"backup"`, `"overwrite"`, or `"skip"` |
| | `clean_appledouble` | `true` | Auto-clean `._*` after export |
| | `slots` | MIDI 60–72 (C4–C5) | 8 key-zone `(pitch, key_center)` specs |
| `[wavetables]` | `user_root`, `wavetables_dir`, `backup_root`, `manifest_file` | See example | Paths for Wavefinder workflow |
| | `normalize`, `max_frames`, `target_sample_rate`, `include_raw_512`, `cleanup_legacy`, `extra_protected_dirs` | `true`, `64`, `48000`, `true`, `true`, `[]` | DSP normalization & Ref-Lock controls |
| `[multisample]` | `user_root`, `multi_dir`, `backup_root`, `fix_manifest_file`, `migration_manifest_file` | See example | Paths for Multi Player workflow |
| | `clip_threshold`, `large_mb_threshold`, `skip_ref_locked_clip` | `1.05`, `128.0`, `true` | Audit thresholds & Ref-Lock clip safety |
| `[grainer]` | `user_root`, `source_library_root`, `single_samples_dir`, `manifest_file` | See example | Paths for Grainer curation |
| `[singles]` | `source_library_root`, `single_samples_dir`, `backup_root`, `manifest_file` | See example | Paths for Single Player / Stretcher curation |

---

## 8. DSP, MIR & Safety Architecture

- **Ref-Lock Dependency Protection**: Before moving or deleting legacy folders in `Wavetables/` or `Multi-sampled Instruments/`, the auditor scans binary `.sst` project files and `.tvpst` presets in `User/Projects/` and `User/Presets/` (matching both NFC and NFD forms as well as truncated compressed substrings). Any matched directory is locked in place.
- **Zero-SRC Wavefinder Normalization**: Wavetables are phase-indexed by exact sample count per cycle (`2048` or `512`). Time-axis sample-rate conversion destroys cycle alignment. `normalize_wavetable()` updates only the RIFF header to `48000 Hz`, decimates >64-frame tables using endpoint-preserving `round(i * (N-1) / (M-1))` without cross-frame averaging, removes per-frame DC offset, strips `clm ` metadata chunks, and clamps peaks to `0.999`.
- **4-Signal + Autocorrelation MIR Loop Filter**: Combines (1) folder/filename/BPM semantics, (2) WAV `acid` & `smpl` loop chunks, (3) category-aware duration bounds, and (4) 32-window lightweight PCM/float RMS envelope analysis with both multi-peak counting and normalized envelope autocorrelation periodicity—supporting 16/24/32-bit PCM, `WAVE_FORMAT_EXTENSIBLE`, and 32-bit float with zero external dependencies.
- **Adaptive Mastering-Grade FFmpeg Resampling**: Detects at runtime whether your `ffmpeg` includes `--enable-libsoxr`. When available, non-integer `44.1 → 48 kHz` conversion uses `soxr` (`precision=28`); otherwise it falls back to high-tap `swr` (`filter_size=64:phase_shift=10:cutoff=0.98`). 16-bit outputs automatically apply `triangular_hp` TPDF dithering.
- **exFAT-Safe Atomic Writes**: All `.eldrum` and normalized wavetable writes use same-directory temp files + `flush()` + `os.fsync()` + `safe_replace()` (with exponential-backoff retry for transient Windows Explorer / antivirus `PermissionError` locks).

---

## 9. Troubleshooting & Recovery Cookbook

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `Missing config.toml` | First run without initialization | Run `python3 run.py init` (or `cp config.example.toml config.toml`) |
| `Source directory not found` | SD card not mounted or wrong drive letter | Mount SD card, check `python3 run.py doctor`, update `[paths]` in `config.toml` |
| `Cannot compute relative path across different drives` | Exporting locally while `source_root` is on SD card (Windows) | Use `--path-mode prefix_override --prefix "../../../Samples"` or export directly to the SD card |
| `ffmpeg is required` | Running `grainer-curate` or `single-curate` without FFmpeg | Install FFmpeg (`brew install ffmpeg` / `winget install Gyan.FFmpeg` / `sudo apt install ffmpeg`) |
| `PySide6 is required for the Desktop GUI` | Running `app.py` without GUI extra | Run `pip install ".[gui]"` (CLI commands require zero packages) |
| Tonverk shows `._Filename.wav` in browser | macOS Finder wrote AppleDouble sidecars on exFAT | Run `python3 run.py clean-sd --all --eject` before unplugging the SD card |
| Need to undo `wt-organize` or `multi-organize` | Want original folder layout back | Run `python3 run.py wt-rollback` or `python3 run.py multi-rollback` (always preview with `--dry-run` first) |
