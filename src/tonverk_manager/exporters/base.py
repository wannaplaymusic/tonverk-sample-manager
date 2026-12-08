"""Abstract exporter interface for Phase 2 multi-format extensibility."""

from __future__ import annotations

import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from ..models import DrumKit


@dataclass(frozen=True)
class ExportResult:
    kit: DrumKit
    output_path: Path
    content: str
    written: bool
    status: str = "written"  # "written" | "skipped_exists" | "backed_up_and_written" | "dry_run"


class BaseExporter(ABC):
    """Base class for all hardware/DAW drum kit exporters."""

    format_name: str = "base"

    @abstractmethod
    def target_path(self, kit: DrumKit, output_dir: Path) -> Path:
        """Compute the destination file path for a given DrumKit."""

    @abstractmethod
    def render(self, kit: DrumKit, output_path: Path) -> str:
        """Render the DrumKit into its text/mapping representation."""

    def export_all(
        self,
        kits: Iterable[DrumKit],
        output_dir: Path,
        *,
        dry_run: bool = False,
        overwrite_policy: str = "backup",  # "backup" | "overwrite" | "skip"
    ) -> list[ExportResult]:
        results: list[ExportResult] = []
        resolved_out = output_dir.expanduser().resolve()
        backup_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        for kit in kits:
            out_path = self.target_path(kit, resolved_out)
            content = self.render(kit, out_path)

            if dry_run:
                results.append(
                    ExportResult(
                        kit=kit,
                        output_path=out_path,
                        content=content,
                        written=False,
                        status="dry_run",
                    )
                )
                continue

            status = "written"
            if out_path.exists():
                if overwrite_policy == "skip":
                    results.append(
                        ExportResult(
                            kit=kit,
                            output_path=out_path,
                            content=content,
                            written=False,
                            status="skipped_exists",
                        )
                    )
                    continue
                if overwrite_policy == "backup":
                    rel_to_out = out_path.relative_to(resolved_out)
                    backup_path = resolved_out / "_backup" / backup_stamp / rel_to_out
                    backup_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(out_path, backup_path)
                    status = "backed_up_and_written"

            out_path.parent.mkdir(parents=True, exist_ok=True)
            # Atomic write: write to temp file in same dir, then replace
            tmp_path = out_path.with_name(f".{out_path.name}.tmp")
            tmp_path.write_text(content, encoding="utf-8", newline="\n")
            tmp_path.replace(out_path)

            results.append(
                ExportResult(
                    kit=kit,
                    output_path=out_path,
                    content=content,
                    written=True,
                    status=status,
                )
            )
        return results
