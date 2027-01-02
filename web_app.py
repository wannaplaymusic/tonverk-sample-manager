#!/usr/bin/env python3
"""Standalone launcher for the Zero-Dependency Local Web Workbench (also used as PyInstaller entrypoint)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    ROOT_DIR = Path(__file__).resolve().parent
    SRC_DIR = ROOT_DIR / "src"
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))


def _default_app_config() -> Path:
    if getattr(sys, "frozen", False):
        # Store config.toml in a writable user folder so macOS .app bundles stay clean & writable.
        cfg_dir = Path.home() / ".tonverk-sample-manager"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        return cfg_dir / "config.toml"
    return Path(__file__).resolve().parent / "config.toml"


def main(argv: list[str] | None = None) -> int:
    from tonverk_manager import __version__
    from tonverk_manager.web import launch_web_workbench

    parser = argparse.ArgumentParser(
        prog="TonverkSampleManager",
        description="Tonverk Sample Manager — Local-First Web Workbench (100% Offline)",
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-c", "--config", type=Path, default=_default_app_config())
    parser.add_argument("--port", type=int, default=0, help="Loopback port (0 = auto)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    parser.add_argument("--lang", choices=["en", "zh-TW", "ja"], default=None)
    args = parser.parse_args(argv)
    return launch_web_workbench(
        args.config,
        port=args.port,
        open_browser=not args.no_browser,
        lang=args.lang,
    )


if __name__ == "__main__":
    raise SystemExit(main())
