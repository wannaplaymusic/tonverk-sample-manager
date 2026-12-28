"""Sample library scanner and catalog persistence.

Scans a root folder for supported audio files, extracts path metadata,
and supports saving/loading a JSON catalog for Phase 2 features
(search, tagging, audio preview, multi-format export).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from .config import ScanConfig
from .models import SampleEntry
from .wav_io import atomic_write_text

_NATURAL_SPLIT_RE = re.compile(r"(\d+)")


def natural_sort_key(text: str) -> list[int | str]:
    """Sort strings naturally so '2-Kick.wav' comes before '10-Kick.wav'."""
    return [
        int(part) if part.isdigit() else part.lower()
        for part in _NATURAL_SPLIT_RE.split(text)
    ]


class SampleScanner:
    """Walks a sample root directory and builds normalized SampleEntry objects."""

    def __init__(self, config: ScanConfig) -> None:
        self.config = config
        self._extensions = {ext.lower() for ext in config.extensions}
        self._ignore_dirs = set(config.ignore_dirs)

    def scan(
        self,
        source_root: Path,
        *,
        exclude_top_folders: set[str] | None = None,
        include_size: bool = False,
    ) -> list[SampleEntry]:
        root = source_root.expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Source directory not found: {root}")

        entries: list[SampleEntry] = []
        excluded_lower = {f.lower() for f in (exclude_top_folders or ())}

        for dirpath, dirnames, filenames in os.walk(root):
            current_dir = Path(dirpath)
            rel_dir = current_dir.relative_to(root)

            # Filter directories in-place so os.walk won't descend into ignored/excluded dirs
            if rel_dir == Path("."):
                dirnames[:] = sorted(
                    (
                        d
                        for d in dirnames
                        if d not in self._ignore_dirs
                        and not (self.config.ignore_hidden and d.startswith("."))
                        and d.lower() not in excluded_lower
                    ),
                    key=natural_sort_key,
                )
                if not self.config.recursive:
                    dirnames.clear()
                continue

            dirnames[:] = sorted(
                (
                    d
                    for d in dirnames
                    if d not in self._ignore_dirs
                    and not (self.config.ignore_hidden and d.startswith("."))
                ),
                key=natural_sort_key,
            )

            parts = rel_dir.parts
            top_folder = parts[0]
            subfolders = list(parts[1:])

            for fname in sorted(filenames, key=natural_sort_key):
                if self.config.ignore_hidden and fname.startswith("."):
                    continue
                # macOS AppleDouble resource fork files on FAT32/exFAT SD cards
                if fname.startswith("._"):
                    continue

                fpath = current_dir / fname
                ext = fpath.suffix.lower()
                if ext not in self._extensions:
                    continue

                rel_posix = fpath.relative_to(root).as_posix()
                size_bytes = 0
                if include_size:
                    try:
                        size_bytes = fpath.stat().st_size
                    except OSError:
                        size_bytes = 0

                entries.append(
                    SampleEntry(
                        abs_path=fpath,
                        rel_path=rel_posix,
                        top_folder=top_folder,
                        subfolders=subfolders,
                        filename=fname,
                        stem=fpath.stem,
                        extension=ext,
                        size_bytes=size_bytes,
                    )
                )

            if not self.config.recursive:
                dirnames.clear()

        return entries


def save_catalog(
    entries: Iterable[SampleEntry],
    catalog_path: Path,
    source_root: Path,
) -> Path:
    """Persist scanned & classified sample catalog as JSON for Phase 2 extensibility."""
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    entry_list = list(entries)
    payload = {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "source_root": str(source_root),
        "total_samples": len(entry_list),
        "samples": [e.to_dict() for e in entry_list],
    }
    atomic_write_text(
        catalog_path,
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return catalog_path
