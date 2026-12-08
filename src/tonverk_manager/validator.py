"""SD card `.eldrum` health validator and macOS AppleDouble (`._*`) cleaner."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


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


def validate_eldrum_directory(drum_sets_dir: Path) -> ValidationReport:
    """Scan all `.eldrum` files in a directory and verify every referenced sample exists."""
    root = drum_sets_dir.expanduser().resolve()
    report = ValidationReport()
    if not root.is_dir():
        raise FileNotFoundError(f"找不到 Drum Sets 目錄：{root}")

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
    """Clean macOS `._*` AppleDouble ghost files using `dot_clean -m` (or direct unlink fallback)."""
    root = target_dir.expanduser().resolve()
    if not root.is_dir():
        return False, f"目錄不存在：{root}"

    before_count = sum(1 for p in root.rglob("._*") if p.is_file())
    if sys.platform == "darwin":
        dot_clean = shutil.which("dot_clean")
        if dot_clean:
            proc = subprocess.run(
                [dot_clean, "-m", str(root)],
                capture_output=True,
                text=True,
            )
            after_count = sum(1 for p in root.rglob("._*") if p.is_file())
            removed = max(0, before_count - after_count)
            if proc.returncode == 0:
                return True, f"dot_clean 完成（清理了 {removed} 個 ._* 幽靈檔）"

    # Fallback: remove `._*` files directly
    removed = 0
    for p in list(root.rglob("._*")):
        if p.is_file():
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    return True, f"已直接移除 {removed} 個 ._* 幽靈檔"
