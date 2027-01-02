"""SD card `.eldrum` health validator and macOS ghost file (`._*` / `.DS_Store`) cleaner."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# Root-level macOS volume metadata folders to leave untouched during full-card scans.
# Note: Elektron Tonverk's own `.system/` directory is NOT skipped here so any accidental
# `._*` inside it would still be detected, while normal Tonverk files like `active_project`
# are strictly preserved.
MACOS_SYSTEM_ROOT_DIRS: frozenset[str] = frozenset(
    {".Spotlight-V100", ".Trashes", ".fseventsd", ".TemporaryItems"}
)


@dataclass(frozen=True)
class BrokenSampleLink:
    eldrum_path: Path
    sample_ref: str
    resolved_path: Path


@dataclass
class ValidationReport:
    scanned_eldrum_count: int = 0
    total_sample_links: int = 0
    broken_links: list[BrokenSampleLink] = field(default_factory=list)
    parse_errors: list[tuple[Path, str]] = field(default_factory=list)
    appledouble_files: list[Path] = field(default_factory=list)

    @property
    def is_healthy(self) -> bool:
        return not self.broken_links and not self.parse_errors


@dataclass
class GhostScanReport:
    root: Path
    scanned_dirs: int = 0
    scanned_files: int = 0
    appledouble_files: list[Path] = field(default_factory=list)
    ds_store_files: list[Path] = field(default_factory=list)
    macosx_dirs: list[Path] = field(default_factory=list)
    logical_bytes: int = 0
    allocated_bytes: int = 0
    by_top_folder: dict[str, int] = field(default_factory=dict)
    errors: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def total_ghost_files(self) -> int:
        return len(self.appledouble_files) + len(self.ds_store_files)

    @property
    def is_clean(self) -> bool:
        return self.total_ghost_files == 0 and not self.macosx_dirs


@dataclass
class GhostCleanResult:
    root: Path
    dry_run: bool
    before: GhostScanReport
    removed_appledouble: int = 0
    removed_ds_store: int = 0
    removed_macosx_dirs: int = 0
    remaining_appledouble: int = 0
    remaining_ds_store: int = 0
    remaining_macosx_dirs: int = 0
    errors: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def verified_clean(self) -> bool:
        return (
            self.remaining_appledouble == 0
            and self.remaining_ds_store == 0
            and self.remaining_macosx_dirs == 0
        )


def validate_eldrum_directory(drum_sets_dir: Path) -> ValidationReport:
    """Scan all `.eldrum` files in a directory and verify every referenced sample exists."""
    root = drum_sets_dir.expanduser().resolve()
    report = ValidationReport()
    if not root.is_dir():
        raise FileNotFoundError(f"Drum Sets directory not found: {root}")

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        # Skip internal backup folders created by overwrite_policy="backup"
        rel_parts = path.relative_to(root).parts
        if "_backup" in rel_parts:
            continue
        if path.name.startswith("._"):
            report.appledouble_files.append(path)
            continue
        if path.suffix.lower() != ".eldrum":
            continue

        report.scanned_eldrum_count += 1
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
        except Exception as exc:
            report.parse_errors.append((path, str(exc)))
            continue

        for zone in data.get("key-zones", []):
            for layer in zone.get("velocity-layers", []):
                for slot in layer.get("sample-slots", []):
                    sample_ref = slot.get("sample")
                    if not isinstance(sample_ref, str):
                        continue
                    report.total_sample_links += 1
                    resolved = (path.parent / sample_ref).resolve()
                    if not resolved.is_file():
                        report.broken_links.append(
                            BrokenSampleLink(
                                eldrum_path=path,
                                sample_ref=sample_ref,
                                resolved_path=resolved,
                            )
                        )

    return report


def clean_appledouble_files(target_dir: Path) -> tuple[bool, str]:
    """Clean macOS `._*` AppleDouble ghost files using `dot_clean -m` (or fast scandir unlink fallback)."""
    root = target_dir.expanduser().resolve()
    if not root.is_dir():
        return False, f"Directory not found: {root}"

    before = scan_sd_ghost_files(root, include_ds_store=False, include_macosx_dirs=False)
    before_count = len(before.appledouble_files)
    if before_count == 0:
        return True, "No ._* ghost files found (0)"

    if sys.platform == "darwin":
        dot_clean = shutil.which("dot_clean")
        if dot_clean:
            proc = subprocess.run(
                [dot_clean, "-m", str(root)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            after = scan_sd_ghost_files(root, include_ds_store=False, include_macosx_dirs=False)
            removed = max(0, before_count - len(after.appledouble_files))
            if proc.returncode == 0:
                return True, f"dot_clean completed (removed {removed} ._* ghost files)"

    # Fallback: remove `._*` files directly using the already-scanned list
    removed = 0
    for p in before.appledouble_files:
        try:
            p.unlink()
            removed += 1
        except FileNotFoundError:
            removed += 1
        except OSError:
            pass
    return True, f"Removed {removed} ._* ghost files via direct unlink"


def _stat_sizes(entry: os.DirEntry[str]) -> tuple[int, int]:
    """Return (logical_bytes, allocated_bytes) for a matched ghost file."""
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return 0, 0
    logical = int(st.st_size)
    blocks = getattr(st, "st_blocks", None)
    allocated = int(blocks) * 512 if isinstance(blocks, int) and blocks > 0 else logical
    return logical, allocated


def scan_sd_ghost_files(
    target_dir: Path,
    *,
    include_ds_store: bool = True,
    include_macosx_dirs: bool = True,
) -> GhostScanReport:
    """Fast `os.scandir` scan for macOS ghost files (`._*`, `.DS_Store`, `__MACOSX`).

    Avoids calling `stat()` on normal audio files so scanning large exFAT SD cards
    stays fast. Preserves root-level macOS volume metadata folders and Tonverk `.system/`.
    """
    root = target_dir.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Target directory not found: {root}")

    report = GhostScanReport(root=root)
    top_counts: Counter[str] = Counter()

    def _walk(dir_path: Path, depth: int, top_folder: str) -> None:
        try:
            it = os.scandir(dir_path)
        except OSError as exc:
            report.errors.append((dir_path, str(exc)))
            return

        with it:
            for entry in it:
                name = entry.name
                cur_top = name if depth == 0 else top_folder
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError as exc:
                    report.errors.append((Path(entry.path), str(exc)))
                    continue

                if is_dir:
                    if depth == 0 and name in MACOS_SYSTEM_ROOT_DIRS:
                        continue
                    report.scanned_dirs += 1
                    if include_macosx_dirs and name == "__MACOSX":
                        report.macosx_dirs.append(Path(entry.path))
                        top_counts[cur_top if depth > 0 else "."] += 1
                        continue
                    _walk(Path(entry.path), depth + 1, cur_top)
                else:
                    report.scanned_files += 1
                    bucket = cur_top if depth > 0 else "."
                    if name.startswith("._"):
                        logical, allocated = _stat_sizes(entry)
                        report.appledouble_files.append(Path(entry.path))
                        report.logical_bytes += logical
                        report.allocated_bytes += allocated
                        top_counts[bucket] += 1
                    elif include_ds_store and name == ".DS_Store":
                        logical, allocated = _stat_sizes(entry)
                        report.ds_store_files.append(Path(entry.path))
                        report.logical_bytes += logical
                        report.allocated_bytes += allocated
                        top_counts[bucket] += 1

    _walk(root, 0, ".")
    report.by_top_folder = dict(top_counts.most_common())
    return report


def clean_sd_ghost_files(
    target_dir: Path,
    *,
    dry_run: bool = False,
    include_ds_store: bool = True,
    include_macosx_dirs: bool = True,
    verify: bool = True,
) -> GhostCleanResult:
    """Scan and remove macOS ghost files (`._*`, `.DS_Store`, `__MACOSX`) across a target or full SD card."""
    before = scan_sd_ghost_files(
        target_dir,
        include_ds_store=include_ds_store,
        include_macosx_dirs=include_macosx_dirs,
    )
    if dry_run:
        return GhostCleanResult(
            root=before.root,
            dry_run=True,
            before=before,
            remaining_appledouble=len(before.appledouble_files),
            remaining_ds_store=len(before.ds_store_files),
            remaining_macosx_dirs=len(before.macosx_dirs),
            errors=list(before.errors),
        )

    removed_ds = 0
    removed_ad = 0
    removed_macosx = 0
    errors: list[tuple[Path, str]] = list(before.errors)

    # Remove `.DS_Store` first: on macOS exFAT volumes, unlinking `.DS_Store`
    # automatically cleans its paired `._.DS_Store` sidecar too.
    for path in before.ds_store_files:
        try:
            path.unlink()
            removed_ds += 1
        except FileNotFoundError:
            removed_ds += 1
        except OSError as exc:
            errors.append((path, str(exc)))

    for path in before.appledouble_files:
        try:
            path.unlink()
            removed_ad += 1
        except FileNotFoundError:
            # Already auto-removed by macOS exFAT driver when paired file (e.g. `.DS_Store`) was unlinked
            removed_ad += 1
        except OSError as exc:
            errors.append((path, str(exc)))

    for dir_path in before.macosx_dirs:
        try:
            shutil.rmtree(dir_path)
            removed_macosx += 1
        except FileNotFoundError:
            removed_macosx += 1
        except OSError as exc:
            errors.append((dir_path, str(exc)))

    if verify:
        after = scan_sd_ghost_files(
            before.root,
            include_ds_store=include_ds_store,
            include_macosx_dirs=include_macosx_dirs,
        )
        rem_ad = len(after.appledouble_files)
        rem_ds = len(after.ds_store_files)
        rem_mx = len(after.macosx_dirs)
    else:
        rem_ad = max(0, len(before.appledouble_files) - removed_ad)
        rem_ds = max(0, len(before.ds_store_files) - removed_ds)
        rem_mx = max(0, len(before.macosx_dirs) - removed_macosx)

    return GhostCleanResult(
        root=before.root,
        dry_run=False,
        before=before,
        removed_appledouble=removed_ad,
        removed_ds_store=removed_ds,
        removed_macosx_dirs=removed_macosx,
        remaining_appledouble=rem_ad,
        remaining_ds_store=rem_ds,
        remaining_macosx_dirs=rem_mx,
        errors=errors,
    )


def _resolve_macos_volume_root(root: Path) -> Path:
    """Collapse `/Volumes/<VOL>/sub/dir` to `/Volumes/<VOL>` for reliable `diskutil eject`."""
    if len(root.parts) >= 3 and root.parts[0] in ("/", "\\") and root.parts[1] == "Volumes":
        return Path("/Volumes") / root.parts[2]
    return root


def eject_volume(target_dir: Path) -> tuple[bool, str]:
    """Flush filesystem buffers and safely eject a mounted volume across macOS, Windows, and Linux."""
    root = target_dir.expanduser().resolve()
    if hasattr(os, "sync"):
        try:
            os.sync()
        except OSError:
            pass

    if sys.platform == "darwin":
        vol_root = _resolve_macos_volume_root(root)
        diskutil = shutil.which("diskutil")
        if diskutil:
            try:
                proc = subprocess.run(
                    [diskutil, "eject", str(vol_root)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"macOS eject failed ({exc}); please eject {vol_root} manually."
            msg = (proc.stdout or proc.stderr).strip()
            if proc.returncode == 0:
                return True, msg or f"Safely ejected {vol_root}"
            return False, msg or f"Eject failed (returncode={proc.returncode})"
        return False, "diskutil not found; please eject the SD card manually."

    if sys.platform == "win32":
        drive = root.drive
        if drive and len(drive) >= 2 and drive[1] == ":":
            drive_letter = drive[:2].upper()
            powershell = shutil.which("powershell") or shutil.which("pwsh")
            if powershell:
                ps_cmd = (
                    "$shell = New-Object -ComObject Shell.Application; "
                    f"$item = $shell.NameSpace(17).ParseName('{drive_letter}'); "
                    "if ($null -eq $item) { exit 2 }; "
                    "$item.InvokeVerb('Eject')"
                )
                try:
                    proc = subprocess.run(
                        [powershell, "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                    )
                    if proc.returncode == 0:
                        return True, f"Safely ejected {drive_letter} via Windows Shell."
                    detail = (proc.stderr or proc.stdout).strip()
                    return False, detail or f"Windows eject failed for {drive_letter}; please eject manually."
                except (OSError, subprocess.SubprocessError) as exc:
                    return False, f"Windows eject failed ({exc}); please eject {drive_letter} manually."
        return False, f"Synced disk buffers; please eject {root} manually on Windows."

    if sys.platform.startswith("linux"):
        findmnt = shutil.which("findmnt")
        udisksctl = shutil.which("udisksctl")
        if findmnt and udisksctl:
            try:
                src_proc = subprocess.run(
                    [findmnt, "-n", "-o", "SOURCE", "--target", str(root)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                )
                device = src_proc.stdout.strip()
                if src_proc.returncode == 0 and device.startswith("/dev/"):
                    umount_proc = subprocess.run(
                        [udisksctl, "unmount", "-b", device],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                    )
                    if umount_proc.returncode == 0:
                        subprocess.run(
                            [udisksctl, "power-off", "-b", device],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=30,
                        )
                        return True, f"Safely unmounted and powered off {device} ({root})."
                    detail = (umount_proc.stderr or umount_proc.stdout).strip()
                    return False, detail or f"udisksctl unmount failed for {device}; please eject manually."
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"Linux eject failed ({exc}); please eject {root} manually."
        return False, f"Synced disk buffers; please eject {root} manually on Linux."

    return False, f"Synced disk buffers; please eject {root} manually on {sys.platform}."
