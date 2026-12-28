"""Desktop PySide6 GUI package for Tonverk Sample Manager (lazy launch_app keeps stdlib submodules zero-dep)."""

from __future__ import annotations

from pathlib import Path


def launch_app(config_path: Path | None = None) -> int:
    from .main_window import launch_app as _launch_app

    return _launch_app(config_path)


__all__ = ["launch_app"]
