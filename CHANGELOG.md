# Changelog

All notable changes to **Tonverk Sample Manager** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [0.4.2] - 2027-01-02

### Added
- **Web Workbench `GradientKitPacker` UI & API**: Added Packing Mode (`Classic by_type` vs `Acoustic Gradient 1x8`) and Gradient Axes (`decay,bright` / `decay` / `bright`) selectors to the Local Web Workbench (with EN / 繁體中文 / 日本語 labels, per-slot decay & brightness Hz display, and gradient-mode `.eldrum` build/validate support).

## [0.4.1] - 2027-01-02

### Fixed & Added
- **Intel Mac (`x86_64`) Native Standalone Release**: Added `macos-15-intel` to `.github/workflows/release.yml` so both Apple Silicon (`TonverkSampleManager-macos-arm64.zip`) and Intel Mac (`TonverkSampleManager-macos-x86_64.zip`) users get native zero-install downloads.
- **Self-Contained Static FFmpeg Bundling**: Switched Release CI from dynamically-linked Homebrew/apt FFmpeg to standalone static FFmpeg binaries (`imageio-ffmpeg` at build time, staged to `bin/ffmpeg(.exe)`), eliminating missing-dylib errors on clean macOS/Linux machines without Homebrew.

## [0.4.0] - 2027-01-02

### Added
- **Zero-Dependency Local Web Workbench (`python3 run.py web` / `web_app.py`)**: 100% offline loopback (`127.0.0.1`) web workbench covering all 5 Tonverk machines (Subtracks `.eldrum`, Wavefinder Wavetables, Multi Player `.elmulti`, Grainer, Single Player / Stretcher, Full-SD Ghost Cleaner & Safe Eject) with native browser **16/24/32-bit float Web Audio audition**, per-session CSRF token protection, and strict WAV path-traversal guardrails.
- **Standalone Cross-Platform Releases with Bundled FFmpeg**: Added `packaging/build_release.py`, `ffmpeg_bin.py`, and `.github/workflows/release.yml` to automatically build & publish macOS, Windows (`--onedir`), and Linux standalone archives with FFmpeg bundled directly inside.
- **Unified Trilingual Localization (`en` / `zh-TW` / `ja`)**: Consolidated all UI and safety messages into `src/tonverk_manager/locales/{en,zh-TW,ja}.json` with CI key-parity tests, `--lang ja` CLI support, and complete Japanese manual (`docs/USER_MANUAL.ja.md`).
- **Zero-Config Beginner Onboarding**: Automatic SD card detection & safe fallback onboarding dialog/card (choose SD card folder or launch 1-click Demo Sandbox) without manually editing `config.toml`.
- **3-OS Safe Eject & Pre-Write Safety Guardrails**: Extended `eject_volume()` to macOS (`diskutil`), Windows (PowerShell `Shell.Application`), and Linux (`findmnt` + `udisksctl`), plus `safety.py` disk-space checks, read-only SD lock probes, and trilingual friendly OS error messages.

## [0.3.0] - 2026-12-28

### Security & Data Safety
- **Multi-WAV `.elmulti` Safe Rename**: `multi-fix` now builds an exact per-WAV filename mapping so multi-file `.elmulti` instruments (such as SFZ/EXS24 conversions from `elmconv`) rename cleanly without clobbering key-zone references.
- **Collision-Safe Directory Renaming**: `_safe_rename_path` uses `os.path.samefile()` to distinguish same-inode case/NFD collisions from distinct sibling directories, preventing partial `__tmp_rename_*` states or silent overwrites.
- **Comprehensive exFAT Atomic Writes**: Extended `atomic_write_text` (`fsync` + retry replace) across `.elmulti` edits, `catalog.json`, and all migration/fix/curation JSON manifests.
- **Scoped Wavetable Scanning**: `wt-audit` and `wt-organize` now scan `wavetables_dir` by default (preventing accidental ingestion of mono hits from `Single Samples/` or `Recordings/`), with explicit `--scan-entire-user` opt-in.
- **CI Hygiene & Lint Gate**: Added `ruff check src tests`, sensitive ops file guard, and `--json` smoke verification to GitHub Actions CI.

### Added
- **OS 1.5.2 Multisample RAM Footprint Audit**: `multi-audit` now reports total WAV footprint and Top 10 heaviest `.elmulti` instruments to help diagnose Tonverk OS 1.5.2 RAM pressure.
- **English-Default CLI & GUI i18n**: Switched default CLI and PySide6 GUI output to clean English with `--lang zh-TW` / `TONVERK_LANG=zh-TW` and a live `EN / 繁體中文` GUI toggle.
- **Machine-Readable `--json` Output**: Added `--json` flag to `multi-audit`, `wt-audit`, `clean-sd`, and `validate` for ecosystem interoperability.
- **GUI Read-Only SD Health Dashboard & Full SD Ghost Cleaner**: Added a read-only SD Health Dashboard tab (Multi Player RAM/diagnostics + Wavefinder tiers + copy-CLI buttons) and full-card ghost cleanup + safe eject buttons in the Validator tab.
- **Single Player Rollback (`single-rollback`)**: Added one-click undo for `single-curate` restoring `2-Tonal/Basses` from local cold backups.
- **External TOML Rule Profiles (`profiles/*.toml`)**: Zero-dependency `tomllib` profile loader so community users can add custom wavetable/multisample pack rules without editing Python code.

### Fixed
- **Wavefinder `WAVE_FORMAT_EXTENSIBLE` (65534) Support**: Accepted valid mono PCM and 32-bit IEEE float Extensible wavetables exported by Windows DAWs and Tonverk.
- **True SHA-256 Deduplication**: Upgraded Drum Kit `inspect_wav()` content fingerprinting from 64 KB SHA-1 to full/multi-region SHA-256 matching documentation claims.
- **Ref-Lock Precision**: Replaced 12-char prefix matching in `find_project_referenced_instruments` with exact-first + dual-anchor matching to stop sibling instruments (e.g., `DN AMBIENT 1` vs `DN AMBIENT 2`) from falsely locking each other.
- **GUI & CLI Hardening**: Fixed cross-drive `relative_to_output` preview crash in GUI, eliminated search-filter invisible-selection surprises, added graceful `QThread` interruption checks, fixed `config.py` `path_mode` fallback mismatch, expanded `container_folders` in `inspect-genres`, added `--source`/`--single-samples-dir` overrides to `grainer-curate`/`single-curate`, and enabled incremental dedup in `grainer-curate`.

## [0.2.1] - 2026-12-24

### Changed
- **Consolidated WAV I/O (`wav_io.py`)**: Unified WAV header parsing, metadata extraction, and malformed/WAVE_FORMAT_EXTENSIBLE PCM handling into a single shared module.
- **DSP / MIR & Parallel FFmpeg Optimization**: Faster envelope autocorrelation (periodic loop vs. decay discrimination), adaptive FFmpeg resampling filter, and parallelized FFmpeg transcoding for Grainer & Single Player curation.
- **Hardened `.elmulti` & Wavetable Edge Cases**: Safer `.elmulti` reference rewriting with quotes/backslashes, case-insensitive unique path resolution preserving `_wt512r` suffixes, and cleaner multisample rollback directory pruning.
- **GUI & Codebase Hardening**: Improved PySide6 audio playback and main window stability (`gui/audio.py`, `gui/main_window.py`), removed dead code, and synchronized CLI `--version` with package metadata.

### Added
- **Unit Test Coverage**: Added `tests/test_wav_io_and_optimizations.py` (25 tests total passing across WAV I/O, DSP/MIR, wavetables, multisamples, grainer, singles, and full SD card ghost-file cleaner).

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
