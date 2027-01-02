"""Cross-platform pre-write safety guardrails and beginner-friendly OS error formatting."""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
from pathlib import Path

from .i18n import t


def format_bytes_human(num_bytes: int) -> str:
    """Format byte counts into human-readable B/KB/MB/GB/TB strings."""
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def _nearest_existing_dir(path: Path) -> Path:
    cur = path.expanduser().resolve()
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur if cur.is_dir() else cur.parent


def check_disk_space(
    target_dir: Path,
    required_bytes: int,
    *,
    safety_margin: float = 1.15,
    lang: str = "en",
) -> tuple[bool, str]:
    """Verify target volume has enough free space before writing or backing up."""
    if required_bytes <= 0:
        return True, ""
    probe = _nearest_existing_dir(target_dir)
    needed = int(required_bytes * max(1.0, safety_margin))
    try:
        usage = shutil.disk_usage(probe)
    except OSError as exc:
        return False, format_friendly_os_error(exc, target_dir, lang=lang)

    if usage.free < needed:
        return (
            False,
            t(
                lang,
                "err_disk_space_low",
                path=str(probe),
                needed=format_bytes_human(needed),
                available=format_bytes_human(usage.free),
            ),
        )
    return True, ""


def check_directory_writable(target_dir: Path, *, lang: str = "en") -> tuple[bool, str]:
    """Probe write access to catch read-only SD lock switches or OS removable-volume denials."""
    probe_dir = _nearest_existing_dir(target_dir)
    if not probe_dir.exists():
        return False, t(lang, "err_path_not_found", path=str(target_dir))

    fd: int | None = None
    probe_path: Path | None = None
    try:
        fd, raw_name = tempfile.mkstemp(prefix=".tv_write_probe_", dir=str(probe_dir))
        probe_path = Path(raw_name)
        os.close(fd)
        fd = None
        probe_path.unlink(missing_ok=True)
        return True, ""
    except OSError as exc:
        return False, format_friendly_os_error(exc, target_dir, lang=lang)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if probe_path is not None:
            try:
                probe_path.unlink(missing_ok=True)
            except OSError:
                pass


def format_friendly_os_error(
    exc: OSError,
    target_path: Path | None = None,
    *,
    lang: str = "en",
) -> str:
    """Translate raw OS/filesystem errors into actionable trilingual guidance for beginners."""
    path_str = str(target_path) if target_path is not None else str(exc.filename or "(unknown)")
    err_no = getattr(exc, "errno", None)

    if err_no == errno.EROFS:
        return t(lang, "err_read_only_fs", path=path_str)
    if err_no in {errno.EACCES, errno.EPERM} or isinstance(exc, PermissionError):
        return t(lang, "err_permission_denied", path=path_str)
    if err_no == errno.ENOSPC:
        return t(lang, "err_no_space", path=path_str)
    if err_no == errno.ENOENT or isinstance(exc, FileNotFoundError):
        return t(lang, "err_path_not_found", path=path_str)
    return t(lang, "err_dir_not_writable", path=path_str, detail=str(exc))
