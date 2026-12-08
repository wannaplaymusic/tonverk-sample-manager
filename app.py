#!/usr/bin/env python3
"""Standalone desktop GUI launcher for Tonverk Sample Manager."""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tonverk_manager.gui import launch_app  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(launch_app(ROOT_DIR / "config.toml"))
