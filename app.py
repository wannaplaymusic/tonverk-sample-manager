#!/usr/bin/env python3
"""Standalone desktop GUI launcher for Tonverk Sample Manager."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def main() -> int:
    config_path = ROOT_DIR / "config.toml"
    if not config_path.is_file():
        print(
            "[Tonverk Sample Manager] Missing config.toml.\n"
            "  Run `python3 run.py init` (auto-detects your Tonverk SD card)\n"
            "  or copy the example file: `cp config.example.toml config.toml`",
            file=sys.stderr,
        )
        return 1

    try:
        from tonverk_manager.gui import launch_app
    except ModuleNotFoundError as exc:
        if "PySide6" in str(exc):
            print(
                "[Tonverk Sample Manager] PySide6 is required for the Desktop GUI.\n"
                "  Install it with:  pip install PySide6   (or: pip install '.[gui]')\n"
                "  Note: The CLI (`python3 run.py --help`) needs zero external packages.",
                file=sys.stderr,
            )
            return 1
        raise

    return launch_app(config_path)


if __name__ == "__main__":
    raise SystemExit(main())
