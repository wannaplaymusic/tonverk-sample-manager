"""Elektron Tonverk Drum Set (.eldrum) TOML exporter."""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

from ..config import TonverkConfig
from ..models import DrumKit, SampleEntry
from .base import BaseExporter

_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_filename(name: str) -> str:
    """Replace characters illegal on FAT32/exFAT SD cards."""
    return _INVALID_FILENAME_CHARS_RE.sub("_", name).strip(" .")


def _format_toml_string(value: str) -> str:
    """Format a TOML literal string using single quotes when safe, matching Tonverk output."""
    if "'" not in value and "\n" not in value and "\r" not in value:
        return f"'{value}'"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class TonverkExporter(BaseExporter):
    """Generates Elektron Tonverk `.eldrum` drum set mapping files."""

    format_name = "tonverk"

    def __init__(self, config: TonverkConfig) -> None:
        self.config = config

    def target_path(self, kit: DrumKit, output_dir: Path) -> Path:
        ext = self.config.file_extension
        if not ext.startswith("."):
            ext = f".{ext}"
        safe_name = _sanitize_filename(kit.name)
        if self.config.group_output_by_genre:
            safe_genre = _sanitize_filename(kit.genre)
            return output_dir / safe_genre / f"{safe_name}{ext}"
        return output_dir / f"{safe_name}{ext}"

    def compute_sample_path(self, sample: SampleEntry, output_path: Path) -> str:
        """Compute the POSIX sample path written into the `.eldrum` file."""
        if self.config.path_mode == "prefix_override":
            prefix = self.config.sample_path_prefix.rstrip("/")
            rel = sample.rel_path.lstrip("/")
            return f"{prefix}/{rel}" if prefix else rel

        # Default: "relative_to_output"
        try:
            rel_os = os.path.relpath(sample.abs_path, start=output_path.parent)
        except ValueError as exc:
            raise ValueError(
                f"Cannot compute relative path across different drives ({sample.abs_path} vs {output_path.parent}). "
                "Use `--path-mode prefix_override --prefix '../../Samples'` or export directly to the same SD card drive."
            ) from exc
        return PurePosixPath(*Path(rel_os).parts).as_posix()

    def render(self, kit: DrumKit, output_path: Path) -> str:
        lines: list[str] = [
            "# ELEKTRON DRUM SET MAPPING FORMAT",
            f"version = {self.config.version}",
            f"name = {_format_toml_string(kit.name)}",
            "",
        ]

        for slot in kit.slots:
            sample_ref = self.compute_sample_path(slot.sample, output_path)
            lines.extend(
                [
                    "[[key-zones]]",
                    f"pitch = {slot.pitch}",
                    f"key-center = {slot.key_center:.1f}",
                    "",
                    "[[key-zones.velocity-layers]]",
                    f"velocity = {self.config.velocity:.1f}",
                    f"strategy = {_format_toml_string(self.config.strategy)}",
                    "",
                    "[[key-zones.velocity-layers.sample-slots]]",
                    f"sample = {_format_toml_string(sample_ref)}",
                    "",
                ]
            )

        return "\n".join(lines)
