"""Unified FFmpeg binary discovery supporting bundled Release builds and system PATH."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _exe_name() -> str:
    return "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"


def find_ffmpeg(explicit: str | None = None) -> str | None:
    """Locate an executable FFmpeg binary in deterministic priority order.

    1. Explicit path argument
    2. `TONVERK_FFMPEG` environment variable
    3. PyInstaller frozen bundle (`_MEIPASS/bin/ffmpeg` or `_MEIPASS/ffmpeg`)
    4. Executable-adjacent `bin/ffmpeg` (for `--onedir` Release archives)
    5. Repository-local `vendor/ffmpeg/ffmpeg`
    6. System `PATH` (`shutil.which("ffmpeg")`)
    """
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return str(p.resolve())
        resolved = shutil.which(explicit)
        if resolved:
            return resolved

    env_bin = os.environ.get("TONVERK_FFMPEG")
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return str(p.resolve())

    exe = _exe_name()
    candidates: list[Path] = []

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        candidates.extend([mp / "bin" / exe, mp / exe])

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([exe_dir / "bin" / exe, exe_dir / exe])

    repo_root = Path(__file__).resolve().parents[2]
    candidates.extend([repo_root / "vendor" / "ffmpeg" / exe, repo_root / "bin" / exe])

    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue

    return shutil.which("ffmpeg")


def describe_ffmpeg_source(ffmpeg_path: str | None) -> str:
    """Return a short label describing whether FFmpeg is bundled, custom, system, or missing."""
    if not ffmpeg_path:
        return "missing"
    low = ffmpeg_path.replace("\\", "/").lower()
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and str(Path(meipass)).replace("\\", "/").lower() in low:
        return "bundled"
    if "/vendor/ffmpeg/" in low or "/bin/ffmpeg" in low:
        repo_root = str(Path(__file__).resolve().parents[2]).replace("\\", "/").lower()
        if low.startswith(repo_root):
            return "bundled"
    if getattr(sys, "frozen", False):
        exe_dir = str(Path(sys.executable).resolve().parent).replace("\\", "/").lower()
        if low.startswith(exe_dir):
            return "bundled"
    return "system"
