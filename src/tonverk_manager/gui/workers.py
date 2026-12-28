"""Background QThread workers for non-blocking SD card scanning, export, validation, cleaning & health audits."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..classifier import SampleClassifier
from ..config import AppConfig
from ..exporters import ExportResult, TonverkExporter
from ..models import DrumKit, PackingReport, SampleEntry
from ..multisample import MultiAuditReport, audit_multisamples
from ..packer import DrumKitPacker
from ..scanner import SampleScanner, save_catalog
from ..validator import (
    ValidationReport,
    clean_appledouble_files,
    clean_sd_ghost_files,
    eject_volume,
    validate_eldrum_directory,
)
from ..wavetables import AuditReport, audit_wavetables


@dataclass
class PipelineSnapshot:
    entries: list[SampleEntry]
    genre_folders: dict[str, list[str]]
    excluded_folders: list[str]
    report: PackingReport


@dataclass
class HealthDashboardSnapshot:
    multi_report: MultiAuditReport | None
    multi_error: str
    wt_report: AuditReport | None
    wt_error: str


class ScanWorker(QThread):
    """Scans source_root, classifies samples (with 4-signal loop detection & SHA-256 dedup), and packs DrumKits."""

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
                    f"Source directory not found:\n{root}\n\n"
                    "Make sure your Tonverk SD card is mounted or select a valid folder."
                )

            classifier = SampleClassifier(
                self.cfg.genre,
                self.cfg.drum_classification,
                self.cfg.audio,
            )

            excluded_folders: list[str] = []
            for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                if self.isInterruptionRequested():
                    return
                if child.is_dir() and not child.name.startswith("."):
                    if classifier.genre_classifier.is_excluded(child.name):
                        excluded_folders.append(child.name)

            scanner = SampleScanner(self.cfg.scan)
            entries = scanner.scan(
                root,
                exclude_top_folders=self.cfg.genre.exclude_folders,
                include_size=False,
            )
            if self.isInterruptionRequested():
                return

            # Classify in small chunks so window close interruption responds promptly
            chunk_size = 128
            for start in range(0, len(entries), chunk_size):
                if self.isInterruptionRequested():
                    return
                classifier.classify_all(entries[start : start + chunk_size], analyze_audio=True)

            if self.isInterruptionRequested():
                return

            packer = DrumKitPacker(
                self.cfg.packing,
                self.cfg.tonverk.slots,
                deduplicate=self.cfg.audio.deduplicate,
            )
            report = packer.pack(entries)
            genre_folders = classifier.summarize_folder_genres(entries)

            if not self.isInterruptionRequested():
                self.finished_ok.emit(
                    PipelineSnapshot(
                        entries=entries,
                        genre_folders=genre_folders,
                        excluded_folders=excluded_folders,
                        report=report,
                    )
                )
        except Exception as exc:
            if not self.isInterruptionRequested():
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
            if self.isInterruptionRequested():
                return
            exporter = TonverkExporter(self.cfg.tonverk)
            results: list[ExportResult] = exporter.export_all(
                self.kits,
                self.cfg.paths.output_dir,
                dry_run=False,
                overwrite_policy=self.cfg.tonverk.overwrite_policy,
            )
            if self.isInterruptionRequested():
                return
            clean_msg = ""
            if self.cfg.tonverk.clean_appledouble:
                _ok, clean_msg = clean_appledouble_files(self.cfg.paths.output_dir)

            catalog_saved = ""
            if self.save_catalog_json and not self.isInterruptionRequested():
                saved = save_catalog(
                    self.entries,
                    self.cfg.paths.catalog_file,
                    self.cfg.paths.source_root,
                )
                catalog_saved = str(saved)
            if not self.isInterruptionRequested():
                self.finished_ok.emit(results, catalog_saved, clean_msg)
        except Exception as exc:
            if not self.isInterruptionRequested():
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
            if not self.isInterruptionRequested():
                self.finished_ok.emit(report)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))


class FullCardCleanWorker(QThread):
    """Scans or cleans macOS ghost files across the entire Tonverk SD card with optional safe eject."""

    finished_ok = Signal(object, object)  # GhostCleanResult, tuple[bool, str] | None
    failed = Signal(str)

    def __init__(
        self,
        sd_root: Path,
        *,
        dry_run: bool = True,
        eject: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.sd_root = sd_root
        self.dry_run = dry_run
        self.eject = eject

    def run(self) -> None:
        try:
            res = clean_sd_ghost_files(
                self.sd_root,
                dry_run=self.dry_run,
                include_ds_store=True,
                include_macosx_dirs=True,
                verify=True,
            )
            eject_res: tuple[bool, str] | None = None
            if not self.dry_run and self.eject and res.verified_clean:
                eject_res = eject_volume(res.root)
            if not self.isInterruptionRequested():
                self.finished_ok.emit(res, eject_res)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))


class HealthAuditWorker(QThread):
    """Read-only audit of Multi Player (.elmulti) and Wavefinder wavetables for the SD Health Dashboard."""

    finished_ok = Signal(object)  # HealthDashboardSnapshot
    failed = Signal(str)

    def __init__(self, cfg: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg

    def run(self) -> None:
        try:
            multi_report: MultiAuditReport | None = None
            multi_error = ""
            wt_report: AuditReport | None = None
            wt_error = ""

            if not self.isInterruptionRequested():
                try:
                    multi_report = audit_multisamples(
                        self.cfg.multisample.user_root,
                        self.cfg.multisample.multi_dir,
                        clip_threshold=self.cfg.multisample.clip_threshold,
                        large_mb_threshold=self.cfg.multisample.large_mb_threshold,
                    )
                except Exception as exc:
                    multi_error = str(exc)

            if not self.isInterruptionRequested():
                try:
                    wt_report = audit_wavetables(
                        self.cfg.wavetables.user_root,
                        self.cfg.wavetables.wavetables_dir,
                        normalize=self.cfg.wavetables.normalize,
                        max_frames=self.cfg.wavetables.max_frames,
                        include_raw_512=self.cfg.wavetables.include_raw_512,
                        extra_protected_dirs=self.cfg.wavetables.extra_protected_dirs,
                        scan_entire_user=False,
                    )
                except Exception as exc:
                    wt_error = str(exc)

            if not self.isInterruptionRequested():
                self.finished_ok.emit(
                    HealthDashboardSnapshot(
                        multi_report=multi_report,
                        multi_error=multi_error,
                        wt_report=wt_report,
                        wt_error=wt_error,
                    )
                )
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))
