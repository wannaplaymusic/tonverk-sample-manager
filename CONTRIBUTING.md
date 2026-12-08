# Contributing to Tonverk Sample Manager

Contributions from Elektron Tonverk users, sound designers, and Python developers are warmly welcome!

## Development Setup

```bash
git clone https://github.com/wannaplaymusic/tonverk-sample-manager.git
cd tonverk-sample-manager
cp config.example.toml config.toml
pip install -e ".[dev]"
```

Run the test suite (zero external Python dependencies required):

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Try the synthetic sandbox without plugging in a real SD card:

```bash
python3 run.py demo
```

## Contribution Rules

1. **Never commit audio files or personal paths**: No `.wav`, `.aif`, `.flac`, `.eldrum`, `.elmulti`, `backups/`, `output/`, or personal `config.toml` files. All test audio must be synthesized in memory inside unit tests (see `tests/test_wavetables.py`).
2. **Keep core CLI zero-dependency**: Core modules under `src/tonverk_manager/` must use Python 3.11+ standard library only (GUI `PySide6` and transcoding `ffmpeg` remain strictly optional).
3. **Preserve safety invariants**: Any command modifying SD card files must support `--dry-run`, respect Ref-Lock project dependencies, and maintain cross-platform compatibility (macOS, Windows, Linux).

## Great First Contributions (`good first issue`)

- Add new **hardware / third-party pack classification rules** (Serum, Vital, Hydrasynth, MPC Auto-Sampler).
- Implement a **new exporter** subclassing `BaseExporter` (`src/tonverk_manager/exporters/base.py`) for Octatrack, Digitakt II, or Ableton Drum Rack.
- Add **cross-platform GUI audio preview** (`QtMultimedia` / Windows / Linux fallback in `src/tonverk_manager/gui/audio.py`).
- Add **English i18n strings** to the PySide6 Desktop GUI (`src/tonverk_manager/gui/main_window.py`).
