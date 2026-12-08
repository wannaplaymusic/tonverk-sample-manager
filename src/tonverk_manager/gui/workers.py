"""Background QThread workers for non-blocking SD card scanning, export, and validation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..classifier import SampleClassifier
from ..config import AppConfig
from ..exporters import ExportResult, TonverkExporter
from ..models import DrumKit, PackingReport, SampleEntry
from ..packer import DrumKitPacker
from ..scanner import SampleScanner, save_catalog
from ..validator import ValidationReport, clean_appledouble_files, validate_eldrum_directory


@dataclass
class PipelineSnapshot:
    entries: list[SampleEntry]
    genre_folders: dict[str, list[str]]
    excluded_folders: list[str]
    report: PackingReport


class ScanWorker(QThread):
    """Scans source_root, classifies samples (with 4-signal loop detection & dedup), and packs DrumKits."""

    finished_ok = Signal(object)  # PipelineSnapshot
    failed = Signal(str)

    def __init__(self, cfg: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg

    def run(self) -> None:
        try:
            root = self.cfg.paths.source_root.expanduser().resolve()
            if not root.is_dir():
                raise FileNotFoundError(
                    f"找不到來源資料夾：\n{root}\n\n請確認 Tonverk SD 卡已掛載，或手動選擇來源目錄。"
                )

            classifier = SampleClassifier(
                self.cfg.genre,
                self.cfg.drum_classification,
                self.cfg.audio,
            )

            excluded_folders: list[str] = []
            for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                if child.is_dir() and not child.name.startswith("."):
                    if classifier.genre_classifier.is_excluded(child.name):
                        excluded_folders.append(child.name)

            scanner = SampleScanner(self.cfg.scan)
            entries = scanner.scan(
                root,
                exclude_top_folders=self.cfg.genre.exclude_folders,
                include_size=False,
            )
            classifier.classify_all(entries, analyze_audio=True)

            packer = DrumKitPacker(
                self.cfg.packing,
                self.cfg.tonverk.slots,
                deduplicate=self.cfg.audio.deduplicate,
            )
            report = packer.pack(entries)
            genre_folders = classifier.summarize_folder_genres(entries)

            self.finished_ok.emit(
                PipelineSnapshot(
                    entries=entries,
                    genre_folders=genre_folders,
                    excluded_folders=excluded_folders,
                    report=report,
                )
            )
        except Exception as exc:
            self.failed.emit(str(exc))


class ExportWorker(QThread):
    """Writes selected DrumKits to `.eldrum` files atomically with backup & optional dot_clean."""

    finished_ok = Signal(list, str, str)  # list[ExportResult], catalog_path, dot_clean_msg
    failed = Signal(str)

    def __init__(
        self,
        cfg: AppConfig,
        kits: list[DrumKit],
        entries: list[SampleEntry],
        save_catalog_json: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.kits = kits
        self.entries = entries
        self.save_catalog_json = save_catalog_json

    def run(self) -> None:
        try:
            exporter = TonverkExporter(self.cfg.tonverk)
            results: list[ExportResult] = exporter.export_all(
                self.kits,
                self.cfg.paths.output_dir,
                dry_run=False,
                overwrite_policy=self.cfg.tonverk.overwrite_policy,
            )
            clean_msg = ""
            if self.cfg.tonverk.clean_appledouble:
                _ok, clean_msg = clean_appledouble_files(self.cfg.paths.output_dir)

            catalog_saved = ""
            if self.save_catalog_json:
                saved = save_catalog(
                    self.entries,
                    self.cfg.paths.catalog_file,
                    self.cfg.paths.source_root,
                )
                catalog_saved = str(saved)
            self.finished_ok.emit(results, catalog_saved, clean_msg)
        except Exception as exc:
            self.failed.emit(str(exc))


class ValidateWorker(QThread):
    """Validates all existing `.eldrum` files in output_dir for broken sample links."""

    finished_ok = Signal(object)  # ValidationReport
    failed = Signal(str)

    def __init__(self, target_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.target_dir = target_dir

    def run(self) -> None:
        try:
            report: ValidationReport = validate_eldrum_directory(self.target_dir)
            self.finished_ok.emit(report)
        except Exception as exc:
            self.failed.emit(str(exc))
