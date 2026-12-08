# Changelog

All notable changes to **Tonverk Sample Manager** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [0.2.0] - 2026-12-08

### Added
- **Wavefinder / Waveswarmer (`wavetables/`)**: Full spec parser, missing `_wt512r` detector (e.g. 8×512 hardware banks), zero-SRC 48 kHz / 32-bit float / ≤64-frame endpoint-preserving normalizer, `clm ` chunk stripping, per-frame DC offset removal, Timbre-First numbered library (`00-User`–`10-Raw-512`), Ref-Lock protection, and one-click `wt-rollback`.
- **Multi Player (`multisample/`)**: `.elmulti` auditor catching macOS NFD vs. Tonverk Linux NFC Unicode filename mismatches, risky symbols (`%`), 32-bit float clipping (>1.05), oversized WAVs, and `trim-end` bounds; lossless equal-sample-count `-1.0 dBFS` peak repair (`multi-fix`); Ref-Lock-safe folder organization (`multi-organize`) and `multi-rollback`.
- **Grainer (`grainer/`)**: Strictly read-only DSP-scored sample curator (stereo width, 3–18s golden duration, active ratio, crest factor, highlight slicing) with `ffmpeg` 48 kHz / 24-bit PCM / `-1.0 dBFS` / 8ms fade normalization (`grainer-curate`), including generic auto-discovery fallback for any sample library.
- **Single Player & OS 1.5 Stretcher (`singles/`)**: `single-curate` populating `1-Drum hits/`, C-root `2-Tonal/Leads/`, BPM/Key-prefixed `5-Loops/`, and 48 kHz normalization + loop relocation for `2-Tonal/Basses/` with cross-directory SHA-256 deduplication and generic auto-discovery fallback.
- **First-Time Onboarding (`onboarding.py`)**: Added `init` (cross-platform Tonverk SD card auto-detection), `doctor` (environment & dependency checker), and `demo` (zero-dependency synthetic SD card sandbox).
- **Open-Source Infrastructure**: GitHub Actions cross-platform CI (macOS/Ubuntu/Windows × Python 3.11–3.13), MIT `LICENSE`, `config.example.toml`, split bilingual docs (`README.md` + `README.zh-TW.md`), `CONTRIBUTING.md`, and Issue/PR templates.

### Fixed
- Cross-platform Windows/exFAT safety: `.as_posix()` path comparisons, case-insensitive in-place replace guard, cross-drive `os.path.relpath` friendly error hint, `QDesktopServices.openUrl` in GUI, explicit `ffmpeg` requirement instead of silent raw copy, and non-Latin empty instrument name fallback.

## [0.1.0] - 2026-12-06

### Added
- Initial **Subtracks Drum Kit (`.eldrum`)** generator with 4-signal One-Shot vs. Loop filter, SHA-256 deduplication, 8-slot packing, `.eldrum` link validator, macOS `dot_clean` helper, and PySide6 Swiss Darkroom desktop workbench (`app.py`).
