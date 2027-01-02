# Tonverk Sample Manager

🌐 **English** | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | 📖 **[User Manual (EN)](docs/USER_MANUAL.md)** | 📖 **[操作手冊 (繁中)](docs/USER_MANUAL.zh-TW.md)** | 📖 **[日本語マニュアル](docs/USER_MANUAL.ja.md)**

[![CI](https://github.com/wannaplaymusic/tonverk-sample-manager/actions/workflows/ci.yml/badge.svg)](https://github.com/wannaplaymusic/tonverk-sample-manager/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![CLI: Zero Dependencies](https://img.shields.io/badge/CLI-zero%20dependencies-brightgreen.svg)](pyproject.toml)
[![Tonverk OS](https://img.shields.io/badge/Tonverk%20OS-1.3%20%E2%80%93%201.5.2%2B-E6482E.svg)](#machine-support-matrix)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**A practical, local-first CLI & desktop toolkit for organizing, auditing, repairing, and normalizing Elektron Tonverk SD card libraries—without breaking your existing Projects.**

Built out of real hardware friction (macOS `._*` ghost files, macOS NFD vs. Linux NFC `.elmulti` load errors, 256-frame Serum wavetables, missing `_wt512r` suffixes pitching raw wavetables up two octaves, and hundreds of drum one-shots needing `.eldrum` kits).

> [!WARNING]
> **SD Card Safety & Warranty Disclaimer**
> - **Always make a full offline backup of your Tonverk SD card** (especially `User/Projects/`) before running any write operation.
> - **Always preview with `--dry-run` first.** Although this tool includes `Ref-Lock` project dependency scanning, automatic local cold backups (`./backups/`), and JSON rollback manifests, it is provided **"AS IS"** under the [MIT License](LICENSE) without warranty of any kind.
> - **Non-Affiliation & Trademarks**: This is an independent community project and is **not affiliated with, endorsed by, or sponsored by** Elektron Music Machines MAV AB or any other hardware/software vendor mentioned for compatibility (Elektron, Tonverk, Wavefinder, Waveswarmer, Digitone, Syntakt, Arturia MiniFreak, Intellijel Shapeshifter, Xfer Serum, Roland, etc.). All trademarks belong to their respective owners. **This repository contains software code only—zero audio samples (commercial or personal) are included or distributed.**

---

## Ecosystem Complementarity (Works Alongside Overlook, elmconv & Modwerk)

**Tonverk Sample Manager** does **not** try to replace visual transfer tools or format converters—it serves as your **offline, zero-dependency SD card health auditor, macOS ghost cleaner, and non-destructive normalizer**:

| Community Tool | Primary Job | How Tonverk Sample Manager Complements It |
| :--- | :--- | :--- |
| **Overlook for Tonverk** | Visual kit/instrument/wavetable writing to SD card | Run `clean-sd --all`, Wavefinder zero-SRC decimation, and `validate` before/after transfers |
| **elmconv** | Converting EXS24 / SFZ libraries into `.elmulti` | Run `multi-audit` (OS 1.5.2 RAM footprint + NFD/clipping check) & multi-WAV-safe `multi-fix` |
| **Modwerk** | Community extensions & advanced modifications | Orthogonal & safe: touches only standard `User/` folders, strictly preserves `.system/` & `Elektron/` |
| **Tonverk Sample Manager** | **SD Card Health Gatekeeper & Cleaner** | 30-second sandbox (`demo`), full-card `._*` cleanup + `--eject`, Ref-Lock protection, `--json` audits |

---

## Why This Exists (Before vs. After)

| Hardware Pain Point on Tonverk | Without This Tool | With Tonverk Sample Manager |
| :--- | :--- | :--- |
| **Broken `.elmulti` instruments** | macOS decomposes `Å`/`Ä`/`Ö` to NFD on exFAT while `.elmulti` stores NFC → Linux reports *"File not found"* | `multi-audit` / `multi-fix` repairs both single-WAV & multi-WAV `.elmulti` to pure ASCII while **Ref-Locking** active `User/Projects/*.sst` |
| **OS 1.5.2 Multisample RAM pressure** | Oversized 128 MB+ auto-sampled patches silently bloat project RAM | `multi-audit` reports total WAV footprint & **Top 10 heaviest `.elmulti` instruments** (read-only, `--json` supported) |
| **32-bit float Auto-Sampler clipping** | Recorded zones peaking > `+6 to +10 dBFS` overload FX sends | Lossless fixed-gain rescale to `-1.0 dBFS` with **exact same sample count** (zero `trim-start`/`trim-end` drift) |
| **Wavefinder wavetable pitfalls** | 256-frame Serum tables waste 4× disk; 8×512 raw hardware banks without `_wt512r` play **2 octaves too high** | Zero-SRC normalization to **≤64 frames / 48 kHz header / 32-bit float / stripped `clm ` / DC offset removed** + automatic `_wt512r` tagging (supports `WAVE_FORMAT_EXTENSIBLE`) |
| **Hundreds of loose drum WAVs** | Manually mapping 8-slot Subtrack kits is tedious; loops sneak into one-shot kits | 4-signal One-Shot vs. Loop filter + SHA-256 dedup → auto-generated `.eldrum` kits + link validator |
| **macOS exFAT clutter** | Finder leaves hundreds of `._*` AppleDouble ghost files in hardware browsers | Fast `scandir` full-card cleanup (`clean-sd --all --eject`) with 0-left verification (native unlink on Win/Linux) |

---

## How It Works

```mermaid
flowchart LR
    A["Raw Sample Archive (Read-Only)"] --> B["Tonverk Sample Manager\n(Zero-Deps Python 3.11+)"]
    C["Tonverk SD Card\n/User/Projects & Presets"] -->|Ref-Lock Scan| B
    B -->|Cold Backup + SHA-256| D["Local ./backups/ & Manifests\n(One-Click Rollback)"]
    B -->|Subtracks| E["/User/Drum Sets/*.eldrum"]
    B -->|Wavefinder / Waveswarmer| F["/User/Wavetables/00..10"]
    B -->|Multi Player| G["/User/Multi-sampled Instruments"]
    B -->|Grainer / Single / Stretcher| H["/User/Single Samples/0..5"]
```

---

## Machine Support Matrix

| Tonverk Machine | CLI Support | Desktop GUI (`app.py`) | OS Support | Extra Dependency |
| :--- | :---: | :---: | :--- | :--- |
| **Subtracks (Drum Sets `.eldrum`)** | ✅ Full | ✅ Full (EN/繁中 UI, 1–8 audition*, full SD cleaner) | macOS / Windows / Linux | None (`PySide6` LGPLv3 for GUI) |
| **Wavefinder / Waveswarmer** | ✅ Full (`--json`) | ✅ Read-Only SD Health Dashboard + Copy CLI | macOS / Windows / Linux | None (pure Python stdlib) |
| **Multi Player (`.elmulti`)** | ✅ Full (`--json`) | ✅ Read-Only RAM & Health Dashboard + Copy CLI | macOS / Windows / Linux | None (pure Python stdlib) |
| **Grainer** | ✅ Full | 🗺️ CLI only | macOS / Windows / Linux | `ffmpeg` (external CLI) |
| **Single Player & OS 1.5 Stretcher** | ✅ Full (`single-rollback`) | 🗺️ CLI only | macOS / Windows / Linux | `ffmpeg` (external CLI) |

*\*Desktop GUI defaults to English with a live `EN / 繁體中文` toggle and cross-platform zero-dependency WAV audition (`afplay` on macOS, `paplay`/`aplay`/`ffplay` on Linux, `ffplay`/`winsound` on Windows). CLI defaults to English (`--lang zh-TW` or `TONVERK_LANG=zh-TW` for Traditional Chinese). See the [Complete User Manual](docs/USER_MANUAL.md) for every flag, `config.toml` option, and SOP.*

---

## 30-Second Zero-Risk Tryout (Local Web Workbench or CLI)

**Zero-install Standalone App**: Download the macOS / Windows / Linux archive (with **FFmpeg bundled**) from [GitHub Releases](https://github.com/wannaplaymusic/tonverk-sample-manager/releases), unzip, and run `TonverkSampleManager` — it opens automatically in your browser (`127.0.0.1`, 100% offline, EN / 繁體中文 / 日本語, native 16/24/32-bit float WAV audition, all 5 machines + 1-click Demo Sandbox).

Or run directly from source with zero external dependencies:

```bash
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager

# Launch the zero-dependency Local Web Workbench (auto-opens browser on 127.0.0.1)
python3 run.py web

# Or run the CLI synthetic sandbox without touching any SD card
python3 run.py demo
```

Ready to connect your real Tonverk SD card? Run read-only setup & diagnostics first (touches zero files on your SD card):

```bash
# 1. Auto-detect mounted Tonverk SD card and create config.toml
python3 run.py init

# 2. Check Python, config, SD card paths, ffmpeg, and optional GUI
python3 run.py doctor

# 3. Read-only health checks on your SD card (100% safe)
python3 run.py multi-audit
python3 run.py wt-audit
python3 run.py preview
```

> **Windows users**: Edit `config.toml` to use your drive letter (e.g. `user_root = "E:/User"`, `source_root = "E:/Samples"`). You can also install the package cleanly with `pip install -e .` and run `tonverk-mgr` anywhere.

---

## Command Reference

### Dry-Run Previews (Read-Only — Always Run First)

```bash
# Subtracks Drum Kits
python3 run.py inspect-genres
python3 run.py preview --genre "Dub Techno" --show-files --show-sample-toml
python3 run.py build --dry-run

# Wavefinder / Waveswarmer Wavetables
python3 run.py wt-audit --show-files
python3 run.py wt-organize --dry-run

# Multi Player (.elmulti)
python3 run.py multi-audit --show-issues
python3 run.py multi-fix --dry-run
python3 run.py multi-organize --dry-run

# Grainer & Single Player / Stretcher (generic auto-discovery works on any sample library)
python3 run.py grainer-curate --dry-run
python3 run.py single-curate --dry-run
```

### Apply Changes & Rollback (Writes to SD Card After Local Backup)

```bash
# Generate .eldrum Drum Kits & verify all relative links
python3 run.py build --save-catalog
python3 run.py validate

# Normalize & organize Wavetables (with one-click rollback)
python3 run.py wt-organize
python3 run.py wt-rollback --dry-run

# Repair broken/clipped Multi Player instruments & organize unreferenced folders
python3 run.py multi-fix
python3 run.py multi-organize
python3 run.py multi-rollback --dry-run

# Curate & transcode (48 kHz) Grainer and Single Player / Stretcher samples (with rollback)
python3 run.py grainer-curate
python3 run.py single-curate
python3 run.py single-rollback --dry-run

# Machine-readable JSON audits (for scripting & ecosystem integration)
python3 run.py multi-audit --json
python3 run.py wt-audit --json
python3 run.py clean-sd --all --dry-run --json

# Clean macOS ._* / .DS_Store / __MACOSX ghost files (single dir or full SD card)
python3 run.py clean-sd                   # Clean Drum Sets output dir
python3 run.py clean-sd --all --dry-run   # Read-only full SD card ghost file audit
python3 run.py clean-sd --all             # Clean entire SD card (preserves .system/) & verify 0 left
python3 run.py clean-sd --all --eject     # Clean entire SD card, verify 0 left, and safely eject
```

### Optional Desktop GUI (Subtracks Drum Kit Workbench)

```bash
pip install ".[gui]"
python3 app.py
# Or double-click `Start Tonverk Sample Manager.command` on macOS
```

---

## FAQ & Troubleshooting

<details>
<summary><strong>1. Will this break my existing Tonverk Projects?</strong></summary>

No—commands that move or modify files (`wt-organize`, `multi-fix`, `multi-organize`) first scan `User/Projects/*.sst` and `User/Presets/*.tvpst` to build a **Ref-Lock** whitelist, leaving referenced paths untouched while backing up originals to `./backups/` with rollback manifests in `./output/`. Still, always back up your SD card first.
</details>

<details>
<summary><strong>2. Does Wavefinder normalization use sample-rate conversion (SRC)?</strong></summary>

**Never.** Wavetables are phase-indexed by exact sample count per cycle (2048 or 512 samples). Running time-axis SRC breaks cycle boundaries and causes clicks/detuning. `wt-organize` updates only the WAV header to `48000 Hz`, performs endpoint-preserving uniform frame decimation (`round(i * (N-1) / 63)`) without cross-frame averaging, removes per-frame DC offset, and strips `clm ` chunks.
</details>

<details>
<summary><strong>3. What if I don't have the same sample packs as the author?</strong></summary>

Both `grainer-curate` and `single-curate` automatically fall back to **Keyword + DSP Auto-Discovery** across your `source_library_root`, and both `wt-organize` and `multi-organize` include generic full-path keyword & musical-role fallbacks.
</details>

<details>
<summary><strong>4. Does it work on Windows and Linux?</strong></summary>

Yes—all CLI commands run on macOS, Windows, and Linux with Python 3.11+. On non-macOS systems, `dot_clean` automatically falls back to native Python deletion of `._*` files. `ffmpeg` is only required for `grainer-curate` and `single-curate`.
</details>

<details>
<summary><strong>5. Is this free and offline?</strong></summary>

100% free, open-source (MIT License), and completely offline—no telemetry, no accounts, no network calls.
</details>

---

## Roadmap, Custom Profiles & Community Resources

- **Custom Rule Profiles**: Drop `.toml` files into [`profiles/`](profiles/README.md) to classify your own synth/wavetable packs without editing Python code.
- **v0.4 Ecosystem Exporters**: Community-requested `BaseExporter` targets (Digitakt II, Octatrack, Ableton Drum Rack) — PRs welcome (see [CONTRIBUTING.md](CONTRIBUTING.md)).
- **Releases & Offline Manual**: Download tagged releases from [GitHub Releases](https://github.com/wannaplaymusic/tonverk-sample-manager/releases) and read the full SOP in [`docs/USER_MANUAL.md`](docs/USER_MANUAL.md).

Run the test suite:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

MIT License — see [LICENSE](LICENSE). Optional GUI uses `PySide6` (LGPLv3); optional transcoding invokes your locally installed `ffmpeg` CLI as an external process.
