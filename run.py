#!/usr/bin/env python3
"""Convenience launcher so users can run `python3 run.py <command>` without pip install."""

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tonverk_manager.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
