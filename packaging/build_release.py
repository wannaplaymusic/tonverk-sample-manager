#!/usr/bin/env python3
"""Cross-platform PyInstaller Release packager with embedded standalone FFmpeg (`--onedir` archive).

Usage:
    python3 packaging/build_release.py [--ffmpeg /path/to/ffmpeg] [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_NAME = "TonverkSampleManager"


def _platform_tag() -> str:
    sys_name = platform.system().lower()
    arch = platform.machine().lower()
    if arch in {"amd64", "x64"}:
        arch = "x86_64" if sys_name != "windows" else "amd64"
    if sys_name == "darwin":
        return f"macos-{arch}"
    if sys_name == "windows":
        return f"windows-{arch}"
    return f"linux-{arch}"


def stage_ffmpeg_binary(src_ffmpeg: Path) -> Path:
    """Copy FFmpeg binary to a normalized `ffmpeg` / `ffmpeg.exe` filename for bundling into `bin/`."""
    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    stage_dir = ROOT_DIR / "build" / "ffmpeg_stage"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged = stage_dir / exe_name
    shutil.copy2(src_ffmpeg, staged)
    if sys.platform != "win32":
        staged.chmod(staged.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return staged


def build_pyinstaller_cmd(ffmpeg_path: Path | None) -> list[str]:
    sep = ";" if sys.platform == "win32" else ":"
    locales_dir = ROOT_DIR / "src" / "tonverk_manager" / "locales"
    static_dir = ROOT_DIR / "src" / "tonverk_manager" / "web" / "static"
    example_cfg = ROOT_DIR / "config.example.toml"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        APP_NAME,
        "--paths",
        str(ROOT_DIR / "src"),
        "--add-data",
        f"{locales_dir}{sep}tonverk_manager/locales",
        "--add-data",
        f"{static_dir}{sep}tonverk_manager/web/static",
        "--add-data",
        f"{example_cfg}{sep}.",
        # Keep the Local Web Workbench lightweight by excluding optional PySide6/Qt6
        "--exclude-module",
        "PySide6",
        "--exclude-module",
        "PyQt6",
        "--exclude-module",
        "tkinter",
    ]
    if ffmpeg_path is not None:
        cmd.extend(["--add-binary", f"{ffmpeg_path}{sep}bin"])
    cmd.append(str(ROOT_DIR / "web_app.py"))
    return cmd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build cross-platform Tonverk Sample Manager Release.")
    parser.add_argument("--ffmpeg", type=Path, default=None, help="Explicit ffmpeg binary to bundle")
    parser.add_argument("--dry-run", action="store_true", help="Print build plan without executing PyInstaller")
    args = parser.parse_args(argv)

    ffmpeg_bin: Path | None = None
    if args.ffmpeg:
        ffmpeg_bin = args.ffmpeg.expanduser().resolve()
        if not ffmpeg_bin.is_file():
            print(f"[build_release] Explicit --ffmpeg not found: {ffmpeg_bin}", file=sys.stderr)
            return 1
    else:
        found = shutil.which("ffmpeg")
        if found:
            ffmpeg_bin = Path(found).resolve()

    staged_ffmpeg: Path | None = None
    if ffmpeg_bin is not None:
        staged_ffmpeg = ffmpeg_bin if args.dry_run else stage_ffmpeg_binary(ffmpeg_bin)

    cmd = build_pyinstaller_cmd(staged_ffmpeg)
    print(f"[build_release] Platform : {_platform_tag()}")
    print(f"[build_release] FFmpeg   : {staged_ffmpeg or 'NOT FOUND (Grainer/Single will use system PATH)'}")
    print(f"[build_release] Command  : {' '.join(cmd)}")

    if args.dry_run:
        return 0

    proc = subprocess.run(cmd, cwd=str(ROOT_DIR))
    if proc.returncode != 0:
        return proc.returncode

    dist_dir = ROOT_DIR / "dist" / APP_NAME
    if not dist_dir.is_dir():
        print(f"[build_release] Expected output dir missing: {dist_dir}", file=sys.stderr)
        return 1

    # Archive into release artifact
    release_dir = ROOT_DIR / "dist" / "release"
    release_dir.mkdir(parents=True, exist_ok=True)
    archive_base = release_dir / f"{APP_NAME}-{_platform_tag()}"
    fmt = "zip" if sys.platform in {"win32", "darwin"} else "gztar"
    archive_path = shutil.make_archive(str(archive_base), fmt, root_dir=str(ROOT_DIR / "dist"), base_dir=APP_NAME)
    size_mb = os.path.getsize(archive_path) / (1024 * 1024)
    print(f"[build_release] Packaged : {archive_path} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
