"""Main PySide6 window for Tonverk Sample Manager (Drum Kit & Read-Only SD Health Workbench)."""

from __future__ import annotations

import copy
import sys
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import AppConfig, load_config
from ..exporters import ExportResult, TonverkExporter
from ..i18n import next_lang, resolve_lang
from ..models import DrumKit
from ..onboarding import (
    create_demo_sandbox,
    detect_tonverk_sd_card,
    ensure_config_file,
    write_config_for_sd_root,
)
from ..validator import GhostCleanResult, ValidationReport, clean_appledouble_files
from .audio import SampleAuditionPlayer
from .strings import t
from .theme import SWISS_DARKROOM_QSS
from .workers import (
    ExportWorker,
    FullCardCleanWorker,
    HealthAuditWorker,
    HealthDashboardSnapshot,
    PipelineSnapshot,
    ScanWorker,
    ValidateWorker,
)

ROLE_KIT = Qt.ItemDataRole.UserRole + 1
ROLE_NODE_TYPE = Qt.ItemDataRole.UserRole + 2  # "genre" | "drum" | "kit"


class MainWindow(QMainWindow):
    """Standalone desktop workbench for Subtracks Drum Sets, SD ghost cleanup, and Read-Only SD Health."""

    def __init__(self, config_path: Path) -> None:
        super().__init__()
        self.config_path = config_path
        self.cfg: AppConfig = load_config(config_path)
        self.lang: str = resolve_lang(detect_system=True)
        self.snapshot: PipelineSnapshot | None = None
        self.current_kit: DrumKit | None = None
        self._scan_worker: ScanWorker | None = None
        self._export_worker: ExportWorker | None = None
        self._validate_worker: ValidateWorker | None = None
        self._clean_worker: FullCardCleanWorker | None = None
        self._health_worker: HealthAuditWorker | None = None
        self._updating_checks = False
        self.player = SampleAuditionPlayer()

        self.resize(1380, 880)
        self.setMinimumSize(1080, 700)

        self._build_ui()
        self._apply_language()
        self._load_cfg_into_ui()

    def _tr(self, key: str, **kwargs: object) -> str:
        return t(self.lang, key, **kwargs)

    # ------------------------------------------------------------- Keyboard 1-8
    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QPlainTextEdit, QSpinBox)):
            super().keyPressEvent(event)
            return

        key = event.key()
        if Qt.Key.Key_1 <= key <= Qt.Key.Key_8 and self.current_kit is not None:
            idx = key - Qt.Key.Key_1
            if idx < len(self.current_kit.slots):
                slot = self.current_kit.slots[idx]
                self.player.play(slot.sample.abs_path)
                self.slot_table.selectRow(idx)
                self.status_label.setText(
                    f"▶ Audition Slot {idx + 1} (Pitch {slot.pitch}): {slot.sample.filename}"
                )
                event.accept()
                return
        if key == Qt.Key.Key_Space:
            self.player.stop()
            self.status_label.setText("■ Audition stopped")
            event.accept()
            return

        super().keyPressEvent(event)

    # ------------------------------------------------------------------ UI Build
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(14, 12, 14, 10)
        root_layout.setSpacing(8)

        root_layout.addWidget(self._build_control_panel())
        root_layout.addWidget(self._build_options_panel())

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_workbench_tab(), "")
        self.tabs.addTab(self._build_genre_audit_tab(), "")
        self.tabs.addTab(self._build_loops_tab(), "")
        self.tabs.addTab(self._build_unclassified_tab(), "")
        self.tabs.addTab(self._build_validator_tab(), "")
        self.tabs.addTab(self._build_health_dashboard_tab(), "")
        root_layout.addWidget(self.tabs, stretch=1)

        status_bar = QStatusBar()
        self.setStatusBar(status_bar)
        self.status_label = QLabel("")
        status_bar.addWidget(self.status_label, stretch=1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(180)
        self.progress_bar.setVisible(False)
        status_bar.addPermanentWidget(self.progress_bar)

        self.btn_open_output = QPushButton("")
        self.btn_open_output.clicked.connect(self._open_output_in_file_manager)
        status_bar.addPermanentWidget(self.btn_open_output)

    def _build_control_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("controlPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        top_row = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        self.lbl_title = QLabel("TONVERK SAMPLE MANAGER")
        self.lbl_title.setObjectName("appTitle")
        self.lbl_sub = QLabel("")
        self.lbl_sub.setObjectName("appSubtitle")
        title_box.addWidget(self.lbl_title)
        title_box.addWidget(self.lbl_sub)
        top_row.addLayout(title_box)
        top_row.addStretch()

        self.btn_lang = QPushButton("")
        self.btn_lang.clicked.connect(self._toggle_language)
        self.btn_open_cfg = QPushButton("")
        self.btn_open_cfg.clicked.connect(self._open_config_file)
        self.btn_reload_cfg = QPushButton("")
        self.btn_reload_cfg.clicked.connect(self._reload_config)
        top_row.addWidget(self.btn_lang)
        top_row.addWidget(self.btn_open_cfg)
        top_row.addWidget(self.btn_reload_cfg)
        layout.addLayout(top_row)

        path_row = QHBoxLayout()
        path_row.setSpacing(8)

        self.lbl_src = QLabel("")
        self.lbl_src.setObjectName("sectionLabel")
        self.edit_source = QLineEdit()
        self.edit_source.setPlaceholderText("/Volumes/TONVERK/Samples")
        self.btn_src = QPushButton("")
        self.btn_src.clicked.connect(self._browse_source)

        self.lbl_out = QLabel("")
        self.lbl_out.setObjectName("sectionLabel")
        self.edit_output = QLineEdit()
        self.edit_output.setPlaceholderText("/Volumes/TONVERK/User/Drum Sets")
        self.edit_output.textChanged.connect(self._refresh_current_kit_preview)
        self.btn_out = QPushButton("")
        self.btn_out.clicked.connect(self._browse_output)

        self.btn_scan = QPushButton("")
        self.btn_scan.setObjectName("primaryBtn")
        self.btn_scan.setMinimumWidth(165)
        self.btn_scan.clicked.connect(self._start_scan)

        path_row.addWidget(self.lbl_src)
        path_row.addWidget(self.edit_source, stretch=1)
        path_row.addWidget(self.btn_src)
        path_row.addSpacing(10)
        path_row.addWidget(self.lbl_out)
        path_row.addWidget(self.edit_output, stretch=1)
        path_row.addWidget(self.btn_out)
        path_row.addSpacing(8)
        path_row.addWidget(self.btn_scan)
        layout.addLayout(path_row)

        return panel

    def _build_options_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("optionsPanel")
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(12, 7, 12, 7)
        outer.setSpacing(6)

        row1 = QHBoxLayout()
        row1.setSpacing(10)

        self.lbl_remainder = QLabel("")
        row1.addWidget(self.lbl_remainder)
        self.combo_remainder = QComboBox()
        self.combo_remainder.addItem("", "include")
        self.combo_remainder.addItem("", "skip")
        self.combo_remainder.currentIndexChanged.connect(self._on_remainder_changed)
        row1.addWidget(self.combo_remainder)

        self.lbl_min = QLabel("")
        row1.addWidget(self.lbl_min)
        self.spin_min_partial = QSpinBox()
        self.spin_min_partial.setRange(1, 8)
        self.spin_min_partial.setValue(1)
        row1.addWidget(self.spin_min_partial)

        row1.addSpacing(6)
        self.chk_filter_loops = QCheckBox("")
        self.chk_dedup = QCheckBox("")
        self.chk_group_genre = QCheckBox("")
        self.chk_group_genre.stateChanged.connect(self._refresh_current_kit_preview)
        row1.addWidget(self.chk_filter_loops)
        row1.addWidget(self.chk_dedup)
        row1.addWidget(self.chk_group_genre)
        row1.addStretch()

        self.btn_export_selected = QPushButton("")
        self.btn_export_selected.setObjectName("accentBtn")
        self.btn_export_selected.setEnabled(False)
        self.btn_export_selected.clicked.connect(self._export_selected)
        row1.addWidget(self.btn_export_selected)

        row2 = QHBoxLayout()
        row2.setSpacing(10)

        self.lbl_path_mode = QLabel("")
        row2.addWidget(self.lbl_path_mode)
        self.combo_path_mode = QComboBox()
        self.combo_path_mode.addItem("", "relative_to_output")
        self.combo_path_mode.addItem("", "prefix_override")
        self.combo_path_mode.currentIndexChanged.connect(self._on_path_mode_changed)
        row2.addWidget(self.combo_path_mode)

        self.edit_prefix = QLineEdit()
        self.edit_prefix.setFixedWidth(160)
        self.edit_prefix.setPlaceholderText("../../../Samples")
        self.edit_prefix.textChanged.connect(self._refresh_current_kit_preview)
        row2.addWidget(self.edit_prefix)

        row2.addSpacing(6)
        self.lbl_overwrite = QLabel("")
        row2.addWidget(self.lbl_overwrite)
        self.combo_overwrite = QComboBox()
        self.combo_overwrite.addItem("", "backup")
        self.combo_overwrite.addItem("", "skip")
        self.combo_overwrite.addItem("", "overwrite")
        row2.addWidget(self.combo_overwrite)

        self.chk_dot_clean = QCheckBox("")
        self.chk_save_catalog = QCheckBox("")
        self.chk_save_catalog.setChecked(True)
        row2.addWidget(self.chk_dot_clean)
        row2.addWidget(self.chk_save_catalog)
        row2.addStretch()

        outer.addLayout(row1)
        outer.addLayout(row2)
        return panel

    def _build_workbench_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(6)

        filter_row = QHBoxLayout()
        self.edit_filter = QLineEdit()
        self.edit_filter.textChanged.connect(self._filter_tree)
        self.btn_check_all = QPushButton("")
        self.btn_check_all.clicked.connect(lambda: self._set_visible_checked(True))
        self.btn_uncheck_all = QPushButton("")
        self.btn_uncheck_all.clicked.connect(lambda: self._set_visible_checked(False))
        filter_row.addWidget(self.edit_filter, stretch=1)
        filter_row.addWidget(self.btn_check_all)
        filter_row.addWidget(self.btn_uncheck_all)
        left_layout.addLayout(filter_row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["", ""])
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection_changed)
        self.tree.itemChanged.connect(self._on_tree_item_changed)
        left_layout.addWidget(self.tree, stretch=1)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(4, 0, 0, 0)
        right_layout.setSpacing(8)

        header = QFrame()
        header.setObjectName("inspectorHeader")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(12, 8, 12, 8)
        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)
        self.lbl_kit_title = QLabel("")
        self.lbl_kit_title.setObjectName("kitTitleLabel")
        self.lbl_kit_meta = QLabel("")
        self.lbl_kit_meta.setObjectName("kitMetaLabel")
        meta_col.addWidget(self.lbl_kit_title)
        meta_col.addWidget(self.lbl_kit_meta)
        h_layout.addLayout(meta_col, stretch=1)

        self.btn_stop_audio = QPushButton("")
        self.btn_stop_audio.clicked.connect(self.player.stop)
        h_layout.addWidget(self.btn_stop_audio)
        right_layout.addWidget(header)

        right_splitter = QSplitter(Qt.Orientation.Vertical)

        self.slot_table = QTableWidget(0, 6)
        self.slot_table.setHorizontalHeaderLabels(
            ["Slot", "Pitch / Key", "Filename", "Audio Info", "Source Folder", "Audition"]
        )
        self.slot_table.setAlternatingRowColors(True)
        self.slot_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.slot_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.slot_table.verticalHeader().setVisible(False)
        hdr = self.slot_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.slot_table.setColumnWidth(5, 84)
        right_splitter.addWidget(self.slot_table)

        toml_box = QWidget()
        toml_layout = QVBoxLayout(toml_box)
        toml_layout.setContentsMargins(0, 4, 0, 0)
        toml_layout.setSpacing(4)
        self.lbl_toml_path = QLabel("")
        self.lbl_toml_path.setObjectName("sectionLabel")
        self.toml_preview = QPlainTextEdit()
        self.toml_preview.setObjectName("tomlPreview")
        self.toml_preview.setReadOnly(True)
        toml_layout.addWidget(self.lbl_toml_path)
        toml_layout.addWidget(self.toml_preview, stretch=1)
        right_splitter.addWidget(toml_box)

        right_splitter.setSizes([310, 290])
        right_layout.addWidget(right_splitter, stretch=1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([470, 860])
        layout.addWidget(splitter, stretch=1)
        return container

    def _build_genre_audit_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.lbl_genre_hint = QLabel(
            "Inspect how source folders (including expanded container_folders) map to genres. Edit config.toml and click Reload Config to customize."
        )
        self.lbl_genre_hint.setObjectName("kitMetaLabel")
        layout.addWidget(self.lbl_genre_hint)

        self.genre_table = QTableWidget(0, 3)
        self.genre_table.setHorizontalHeaderLabels(["Genre", "Status", "Source Folders"])
        self.genre_table.setAlternatingRowColors(True)
        self.genre_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.genre_table.verticalHeader().setVisible(False)
        hdr = self.genre_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.genre_table, stretch=1)
        return container

    def _build_loops_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.lbl_loops_info = QLabel("Not scanned yet.")
        self.lbl_loops_info.setObjectName("kitMetaLabel")
        layout.addWidget(self.lbl_loops_info)

        self.loops_table = QTableWidget(0, 5)
        self.loops_table.setHorizontalHeaderLabels(
            ["Genre", "Duration", "Detection Signal", "Relative Path", "Audition"]
        )
        self.loops_table.setAlternatingRowColors(True)
        self.loops_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.loops_table.verticalHeader().setVisible(False)
        hdr = self.loops_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.loops_table.setColumnWidth(4, 84)
        layout.addWidget(self.loops_table, stretch=1)
        return container

    def _build_unclassified_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.lbl_unclassified_info = QLabel("Not scanned yet.")
        self.lbl_unclassified_info.setObjectName("kitMetaLabel")
        layout.addWidget(self.lbl_unclassified_info)

        self.unclassified_table = QTableWidget(0, 3)
        self.unclassified_table.setHorizontalHeaderLabels(["Genre", "Relative Path", "Audition"])
        self.unclassified_table.setAlternatingRowColors(True)
        self.unclassified_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.unclassified_table.verticalHeader().setVisible(False)
        hdr = self.unclassified_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.unclassified_table.setColumnWidth(2, 84)
        layout.addWidget(self.unclassified_table, stretch=1)
        return container

    def _build_validator_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        self.btn_run_validate = QPushButton("")
        self.btn_run_validate.setObjectName("primaryBtn")
        self.btn_run_validate.clicked.connect(self._start_validate)

        self.btn_run_dot_clean = QPushButton("")
        self.btn_run_dot_clean.clicked.connect(self._run_dot_clean_now)

        self.btn_scan_full_sd = QPushButton("")
        self.btn_scan_full_sd.clicked.connect(lambda: self._start_full_sd_clean(dry_run=True, eject=False))

        self.btn_clean_full_sd = QPushButton("")
        self.btn_clean_full_sd.setObjectName("accentBtn")
        self.btn_clean_full_sd.clicked.connect(lambda: self._start_full_sd_clean(dry_run=False, eject=False))

        self.btn_clean_eject = QPushButton("")
        self.btn_clean_eject.clicked.connect(lambda: self._start_full_sd_clean(dry_run=False, eject=True))

        bar.addWidget(self.btn_run_validate)
        bar.addWidget(self.btn_run_dot_clean)
        bar.addSpacing(12)
        bar.addWidget(self.btn_scan_full_sd)
        bar.addWidget(self.btn_clean_full_sd)
        bar.addWidget(self.btn_clean_eject)
        bar.addStretch()
        layout.addLayout(bar)

        self.lbl_val_summary = QLabel("")
        self.lbl_val_summary.setObjectName("kitMetaLabel")
        layout.addWidget(self.lbl_val_summary)

        self.val_table = QTableWidget(0, 3)
        self.val_table.setHorizontalHeaderLabels(["Type", "File / Folder", "Details"])
        self.val_table.setAlternatingRowColors(True)
        self.val_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.val_table.verticalHeader().setVisible(False)
        hdr = self.val_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.val_table, stretch=1)
        return container

    def _build_health_dashboard_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        self.btn_run_health = QPushButton("")
        self.btn_run_health.setObjectName("primaryBtn")
        self.btn_run_health.clicked.connect(self._start_health_audit)

        self.btn_copy_multi_fix = QPushButton("")
        self.btn_copy_multi_fix.clicked.connect(lambda: self._copy_cli_cmd("python3 run.py multi-fix --dry-run"))

        self.btn_copy_wt_org = QPushButton("")
        self.btn_copy_wt_org.clicked.connect(lambda: self._copy_cli_cmd("python3 run.py wt-organize --dry-run"))

        bar.addWidget(self.btn_run_health)
        bar.addSpacing(8)
        bar.addWidget(self.btn_copy_multi_fix)
        bar.addWidget(self.btn_copy_wt_org)
        bar.addStretch()
        layout.addLayout(bar)

        self.lbl_health_summary = QLabel("")
        self.lbl_health_summary.setObjectName("kitMetaLabel")
        layout.addWidget(self.lbl_health_summary)

        splitter = QSplitter(Qt.Orientation.Vertical)

        multi_box = QWidget()
        ml = QVBoxLayout(multi_box)
        ml.setContentsMargins(0, 0, 0, 0)
        self.lbl_health_multi = QLabel("")
        self.lbl_health_multi.setObjectName("sectionLabel")
        ml.addWidget(self.lbl_health_multi)
        self.health_multi_table = QTableWidget(0, 5)
        self.health_multi_table.setHorizontalHeaderLabels(
            ["Instrument", "RAM (MB)", "Zones / WAVs", "Ref-Lock", "Diagnostics"]
        )
        self.health_multi_table.setAlternatingRowColors(True)
        self.health_multi_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.health_multi_table.verticalHeader().setVisible(False)
        mhdr = self.health_multi_table.horizontalHeader()
        mhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        mhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        mhdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        mhdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        mhdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        ml.addWidget(self.health_multi_table, stretch=1)
        splitter.addWidget(multi_box)

        wt_box = QWidget()
        wl = QVBoxLayout(wt_box)
        wl.setContentsMargins(0, 4, 0, 0)
        self.lbl_health_wt = QLabel("")
        self.lbl_health_wt.setObjectName("sectionLabel")
        wl.addWidget(self.lbl_health_wt)
        self.health_wt_table = QTableWidget(0, 4)
        self.health_wt_table.setHorizontalHeaderLabels(
            ["Source Path", "Tier", "Frames x Size", "Planned Target / Issues"]
        )
        self.health_wt_table.setAlternatingRowColors(True)
        self.health_wt_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.health_wt_table.verticalHeader().setVisible(False)
        whdr = self.health_wt_table.horizontalHeader()
        whdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        whdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        whdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        whdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        wl.addWidget(self.health_wt_table, stretch=1)
        splitter.addWidget(wt_box)

        splitter.setSizes([340, 260])
        layout.addWidget(splitter, stretch=1)
        return container

    # -------------------------------------------------------------- i18n Switch
    def _toggle_language(self) -> None:
        self.lang = next_lang(self.lang)
        self._apply_language()
        self._update_export_button_label()
        if self.current_kit is not None:
            self._render_kit_inspector(self.current_kit)

    def _apply_language(self) -> None:
        self.setWindowTitle(self._tr("window_title"))
        self.lbl_sub.setText(self._tr("subtitle", version=__version__))
        self.btn_lang.setText(self._tr("btn_lang"))
        self.btn_open_cfg.setText(self._tr("btn_edit_cfg"))
        self.btn_reload_cfg.setText(self._tr("btn_reload_cfg"))
        self.lbl_src.setText(self._tr("lbl_source"))
        self.lbl_out.setText(self._tr("lbl_output"))
        self.btn_src.setText(self._tr("btn_browse"))
        self.btn_out.setText(self._tr("btn_browse"))
        self.btn_scan.setText(self._tr("btn_scan"))

        self.lbl_remainder.setText(self._tr("lbl_remainder"))
        self.combo_remainder.setItemText(0, self._tr("rem_include"))
        self.combo_remainder.setItemText(1, self._tr("rem_skip"))
        self.lbl_min.setText(self._tr("lbl_min"))
        self.chk_filter_loops.setText(self._tr("chk_loops"))
        self.chk_filter_loops.setToolTip(self._tr("chk_loops_tip"))
        self.chk_dedup.setText(self._tr("chk_dedup"))
        self.chk_group_genre.setText(self._tr("chk_group_genre"))

        self.lbl_path_mode.setText(self._tr("lbl_path_mode"))
        self.combo_path_mode.setItemText(0, self._tr("pm_relative"))
        self.combo_path_mode.setItemText(1, self._tr("pm_prefix"))
        self.lbl_overwrite.setText(self._tr("lbl_overwrite"))
        self.combo_overwrite.setItemText(0, self._tr("ow_backup"))
        self.combo_overwrite.setItemText(1, self._tr("ow_skip"))
        self.combo_overwrite.setItemText(2, self._tr("ow_overwrite"))
        self.chk_dot_clean.setText(self._tr("chk_dot_clean"))
        self.chk_save_catalog.setText(self._tr("chk_save_catalog"))

        self.tabs.setTabText(0, self._tr("tab_workbench"))
        self.tabs.setTabText(1, self._tr("tab_genres"))
        loops_suffix = f" ({len(self.snapshot.report.loop_samples)})" if self.snapshot else ""
        self.tabs.setTabText(2, f"{self._tr('tab_loops')}{loops_suffix}")
        self.tabs.setTabText(3, self._tr("tab_unclassified"))
        self.tabs.setTabText(4, self._tr("tab_validator"))
        self.tabs.setTabText(5, self._tr("tab_health"))

        self.edit_filter.setPlaceholderText(self._tr("filter_placeholder"))
        self.btn_check_all.setText(self._tr("btn_check_all"))
        self.btn_uncheck_all.setText(self._tr("btn_uncheck_all"))
        self.tree.setHeaderLabels([self._tr("tree_hdr_0"), self._tr("tree_hdr_1")])
        self.btn_stop_audio.setText(self._tr("btn_stop_audio"))
        self.btn_open_output.setText(self._tr("btn_open_output"))

        if self.current_kit is None:
            self.lbl_kit_title.setText(self._tr("no_kit_selected"))
            self.lbl_kit_meta.setText(self._tr("no_kit_hint"))
            self.lbl_toml_path.setText(self._tr("lbl_toml_preview"))

        self.btn_run_validate.setText(self._tr("btn_validate"))
        self.btn_run_dot_clean.setText(self._tr("btn_clean_dir"))
        self.btn_scan_full_sd.setText(self._tr("btn_scan_full_sd"))
        self.btn_clean_full_sd.setText(self._tr("btn_clean_full_sd"))
        self.btn_clean_eject.setText(self._tr("btn_clean_eject"))
        if not self.lbl_val_summary.text():
            self.lbl_val_summary.setText(self._tr("val_not_run"))

        self.btn_run_health.setText(self._tr("btn_run_health"))
        self.btn_copy_multi_fix.setText(self._tr("btn_copy_multi_fix"))
        self.btn_copy_wt_org.setText(self._tr("btn_copy_wt_org"))
        if not self.lbl_health_summary.text():
            self.lbl_health_summary.setText(self._tr("health_not_run"))
        self.lbl_health_multi.setText(self._tr("health_multi_hdr"))
        self.lbl_health_wt.setText(self._tr("health_wt_hdr"))

        if not self.status_label.text():
            self.status_label.setText(self._tr("status_ready"))
        self._update_export_button_label()

    # -------------------------------------------------------------- Config Sync
    def _load_cfg_into_ui(self) -> None:
        self.edit_source.setText(str(self.cfg.paths.source_root))
        self.edit_output.setText(str(self.cfg.paths.output_dir))

        idx_rem = self.combo_remainder.findData(self.cfg.packing.remainder_policy)
        if idx_rem >= 0:
            self.combo_remainder.setCurrentIndex(idx_rem)
        self.spin_min_partial.setValue(self.cfg.packing.min_samples_for_partial)

        self.chk_filter_loops.setChecked(self.cfg.audio.filter_loops)
        self.chk_dedup.setChecked(self.cfg.audio.deduplicate)
        self.chk_group_genre.setChecked(self.cfg.tonverk.group_output_by_genre)

        idx_pm = self.combo_path_mode.findData(self.cfg.tonverk.path_mode)
        if idx_pm >= 0:
            self.combo_path_mode.setCurrentIndex(idx_pm)
        self.edit_prefix.setText(self.cfg.tonverk.sample_path_prefix)

        idx_ow = self.combo_overwrite.findData(self.cfg.tonverk.overwrite_policy)
        if idx_ow >= 0:
            self.combo_overwrite.setCurrentIndex(idx_ow)
        self.chk_dot_clean.setChecked(self.cfg.tonverk.clean_appledouble)

        self._on_remainder_changed()
        self._on_path_mode_changed()

    def _effective_config(self) -> AppConfig:
        cfg = copy.deepcopy(self.cfg)
        cfg.paths.source_root = Path(self.edit_source.text().strip()).expanduser()
        cfg.paths.output_dir = Path(self.edit_output.text().strip()).expanduser()
        cfg.packing.remainder_policy = str(self.combo_remainder.currentData())
        cfg.packing.min_samples_for_partial = int(self.spin_min_partial.value())
        cfg.audio.filter_loops = self.chk_filter_loops.isChecked()
        cfg.audio.deduplicate = self.chk_dedup.isChecked()
        cfg.tonverk.path_mode = str(self.combo_path_mode.currentData())
        cfg.tonverk.sample_path_prefix = self.edit_prefix.text().strip()
        cfg.tonverk.group_output_by_genre = self.chk_group_genre.isChecked()
        cfg.tonverk.overwrite_policy = str(self.combo_overwrite.currentData())
        cfg.tonverk.clean_appledouble = self.chk_dot_clean.isChecked()
        return cfg

    def _resolve_sd_root(self) -> Path:
        cfg = self._effective_config()
        candidates = []
        if cfg.wavetables.user_root.name.lower() == "user":
            candidates.append(cfg.wavetables.user_root.parent)
        if cfg.paths.source_root.parent != cfg.paths.source_root:
            candidates.append(cfg.paths.source_root.parent)
        for cand in candidates:
            if cand.is_dir() and ((cand / "User").is_dir() or (cand / "Elektron").is_dir()):
                return cand
        detected = detect_tonverk_sd_card()
        if detected is not None:
            return detected
        return candidates[0] if candidates else Path("/Volumes/TONVERK")

    def _on_remainder_changed(self) -> None:
        self.spin_min_partial.setEnabled(self.combo_remainder.currentData() == "include")

    def _on_path_mode_changed(self) -> None:
        self.edit_prefix.setEnabled(self.combo_path_mode.currentData() == "prefix_override")
        self._refresh_current_kit_preview()

    # --------------------------------------------------------------- Actions
    def _default_browse_dir(self, current_text: str) -> str:
        if current_text and Path(current_text).expanduser().exists():
            return current_text
        if Path("/Volumes").is_dir():
            return "/Volumes"
        return str(Path.home())

    def _browse_source(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Sample Source Root", self._default_browse_dir(self.edit_source.text())
        )
        if chosen:
            self.edit_source.setText(chosen)

    def _browse_output(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Drum Sets Output Directory", self._default_browse_dir(self.edit_output.text())
        )
        if chosen:
            self.edit_output.setText(chosen)

    def _open_config_file(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.config_path)))

    def _reload_config(self) -> None:
        try:
            self.cfg = load_config(self.config_path)
            self._load_cfg_into_ui()
            self.status_label.setText(f"Reloaded config: {self.config_path.name}")
        except Exception as exc:
            QMessageBox.critical(self, "Config Load Failed", str(exc))

    def _open_output_in_file_manager(self) -> None:
        out_dir = Path(self.edit_output.text().strip()).expanduser()
        target = out_dir if out_dir.exists() else out_dir.parent
        if target.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        else:
            QMessageBox.information(self, "Directory Not Found", f"Path does not exist:\n{out_dir}")

    def _copy_cli_cmd(self, cmd: str) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(cmd)
        self.status_label.setText(f"Copied CLI command to clipboard: {cmd}")

    # ------------------------------------------------------------ Scan Pipeline
    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.btn_scan.setEnabled(not busy)
        self.btn_run_validate.setEnabled(not busy)
        self.btn_scan_full_sd.setEnabled(not busy)
        self.btn_clean_full_sd.setEnabled(not busy)
        self.btn_clean_eject.setEnabled(not busy)
        self.btn_run_health.setEnabled(not busy)
        self.btn_export_selected.setEnabled(not busy and self.snapshot is not None and len(self._checked_kits()) > 0)
        self.progress_bar.setVisible(busy)
        if busy:
            self.progress_bar.setRange(0, 0)
        if message:
            self.status_label.setText(message)

    def _start_scan(self) -> None:
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return
        self.player.stop()
        cfg = self._effective_config()
        self._set_busy(True, f"Scanning and analyzing WAVs in {cfg.paths.source_root} ...")
        self._scan_worker = ScanWorker(cfg, self)
        self._scan_worker.finished_ok.connect(self._on_scan_done)
        self._scan_worker.failed.connect(self._on_scan_failed)
        self._scan_worker.start()

    def _on_scan_done(self, snapshot: PipelineSnapshot) -> None:
        self.snapshot = snapshot
        self.current_kit = None
        self._populate_tree(snapshot)
        self._populate_genre_audit(snapshot)
        self._populate_loops(snapshot)
        self._populate_unclassified(snapshot)

        report = snapshot.report
        full_kits = sum(1 for k in report.kits if not k.is_partial)
        partial_kits = sum(1 for k in report.kits if k.is_partial)
        packed_samples = sum(k.sample_count for k in report.kits)

        self.tabs.setTabText(2, f"{self._tr('tab_loops')} ({len(report.loop_samples)})")
        self._set_busy(
            False,
            f"Scan complete: {len(snapshot.entries):,} WAVs · "
            f"{len(snapshot.genre_folders)} genres · "
            f"{packed_samples:,} hits -> {len(report.kits)} kits (full:{full_kits}/partial:{partial_kits}) · "
            f"{len(report.loop_samples)} loops isolated · {len(report.duplicate_samples)} duplicates removed",
        )
        self._update_export_button_label()

    def _on_scan_failed(self, error_msg: str) -> None:
        self._set_busy(False, "Scan failed")
        QMessageBox.warning(self, "Scan Failed", error_msg)

    # ---------------------------------------------------------- Populate Views
    def _populate_tree(self, snapshot: PipelineSnapshot) -> None:
        self._updating_checks = True
        self.tree.clear()

        by_genre: dict[str, dict[str, list[DrumKit]]] = defaultdict(lambda: defaultdict(list))
        for kit in snapshot.report.kits:
            by_genre[kit.genre][kit.drum_type].append(kit)

        for genre in sorted(by_genre.keys(), key=str.lower):
            drum_map = by_genre[genre]
            genre_kit_count = sum(len(ks) for ks in drum_map.values())
            g_item = QTreeWidgetItem([genre, f"{genre_kit_count} kits"])
            g_item.setFlags(g_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            g_item.setCheckState(0, Qt.CheckState.Checked)
            g_item.setData(0, ROLE_NODE_TYPE, "genre")
            self.tree.addTopLevelItem(g_item)

            for drum_type in sorted(drum_map.keys(), key=str.lower):
                kits = drum_map[drum_type]
                sample_total = sum(k.sample_count for k in kits)
                d_item = QTreeWidgetItem([drum_type, f"{sample_total} samples · {len(kits)} kits"])
                d_item.setFlags(d_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                d_item.setCheckState(0, Qt.CheckState.Checked)
                d_item.setData(0, ROLE_NODE_TYPE, "drum")
                g_item.addChild(d_item)

                for kit in kits:
                    k_item = QTreeWidgetItem([kit.name, f"{kit.sample_count}/8"])
                    k_item.setFlags(k_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    k_item.setCheckState(0, Qt.CheckState.Checked)
                    k_item.setData(0, ROLE_NODE_TYPE, "kit")
                    k_item.setData(0, ROLE_KIT, kit)
                    k_item.setForeground(1, QColor("#E5A93C") if kit.is_partial else QColor("#7AD48F"))
                    d_item.addChild(k_item)

            g_item.setExpanded(False)

        self._updating_checks = False

        if self.tree.topLevelItemCount() > 0:
            first_genre = self.tree.topLevelItem(0)
            first_genre.setExpanded(True)
            if first_genre.childCount() > 0:
                first_drum = first_genre.child(0)
                first_drum.setExpanded(True)
                if first_drum.childCount() > 0:
                    self.tree.setCurrentItem(first_drum.child(0))

    def _populate_genre_audit(self, snapshot: PipelineSnapshot) -> None:
        rows: list[tuple[str, str, str]] = []
        for genre, folders in sorted(snapshot.genre_folders.items(), key=lambda x: x[0].lower()):
            rows.append((genre, "Included", ", ".join(folders)))
        for folder in snapshot.excluded_folders:
            rows.append(("—", "Excluded", folder))

        self.genre_table.setRowCount(len(rows))
        for r, (genre, status, folders) in enumerate(rows):
            self.genre_table.setItem(r, 0, QTableWidgetItem(genre))
            st_item = QTableWidgetItem(status)
            st_item.setForeground(QColor("#7AD48F") if status == "Included" else QColor("#8A93A2"))
            self.genre_table.setItem(r, 1, st_item)
            self.genre_table.setItem(r, 2, QTableWidgetItem(folders))

    def _populate_loops(self, snapshot: PipelineSnapshot) -> None:
        loops = snapshot.report.loop_samples
        max_show = 400
        shown = loops[:max_show]
        self.lbl_loops_info.setText(
            f"4-signal detector isolated {len(loops):,} loops (kept out of One-Shot Drum Kits; showing up to {max_show})."
        )
        self.loops_table.setRowCount(len(shown))
        for r, entry in enumerate(shown):
            dur_str = f"{entry.duration_sec:.2f}s" if entry.duration_sec is not None else "—"
            self.loops_table.setItem(r, 0, QTableWidgetItem(entry.genre or "—"))
            self.loops_table.setItem(r, 1, QTableWidgetItem(dur_str))
            reason_item = QTableWidgetItem(entry.loop_reason)
            reason_item.setForeground(QColor("#E5A93C"))
            self.loops_table.setItem(r, 2, reason_item)
            self.loops_table.setItem(r, 3, QTableWidgetItem(entry.rel_path))
            btn = QPushButton(self._tr("btn_play"))
            btn.setObjectName("padPlayBtn")
            btn.clicked.connect(lambda _=False, p=entry.abs_path: self.player.play(p))
            self.loops_table.setCellWidget(r, 4, btn)

    def _populate_unclassified(self, snapshot: PipelineSnapshot) -> None:
        samples = snapshot.report.unclassified_samples
        max_show = 400
        shown = samples[:max_show]
        self.lbl_unclassified_info.setText(
            f"{len(samples):,} samples did not match drum keywords (e.g. Bass, Synth, Pads, FX; showing up to {max_show})."
        )
        self.unclassified_table.setRowCount(len(shown))
        for r, entry in enumerate(shown):
            self.unclassified_table.setItem(r, 0, QTableWidgetItem(entry.genre or "—"))
            self.unclassified_table.setItem(r, 1, QTableWidgetItem(entry.rel_path))
            btn = QPushButton(self._tr("btn_play"))
            btn.setObjectName("padPlayBtn")
            btn.clicked.connect(lambda _=False, p=entry.abs_path: self.player.play(p))
            self.unclassified_table.setCellWidget(r, 2, btn)

    # ------------------------------------------------------ Tree & Selection
    def _sync_parent_check_states(self, parent: QTreeWidgetItem | None) -> None:
        while parent is not None:
            checked = 0
            unchecked = 0
            for i in range(parent.childCount()):
                st = parent.child(i).checkState(0)
                if st == Qt.CheckState.Checked:
                    checked += 1
                elif st == Qt.CheckState.Unchecked:
                    unchecked += 1
            if checked == parent.childCount():
                parent.setCheckState(0, Qt.CheckState.Checked)
            elif unchecked == parent.childCount():
                parent.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                parent.setCheckState(0, Qt.CheckState.PartiallyChecked)
            parent = parent.parent()

    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating_checks or column != 0:
            return
        self._updating_checks = True
        state = item.checkState(0)

        def _set_children(node: QTreeWidgetItem, st: Qt.CheckState) -> None:
            for i in range(node.childCount()):
                ch = node.child(i)
                if not ch.isHidden():
                    ch.setCheckState(0, st)
                    _set_children(ch, st)

        if state in (Qt.CheckState.Checked, Qt.CheckState.Unchecked):
            _set_children(item, state)
        self._sync_parent_check_states(item.parent())
        self._updating_checks = False
        self._update_export_button_label()

    def _set_visible_checked(self, checked: bool) -> None:
        """Toggle check state for visible tree items only (prevents invisible-selection surprise)."""
        self._updating_checks = True
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked

        for i in range(self.tree.topLevelItemCount()):
            g_item = self.tree.topLevelItem(i)
            if g_item.isHidden():
                continue
            for j in range(g_item.childCount()):
                d_item = g_item.child(j)
                if d_item.isHidden():
                    continue
                for k in range(d_item.childCount()):
                    k_item = d_item.child(k)
                    if not k_item.isHidden():
                        k_item.setCheckState(0, state)
                self._sync_parent_check_states(d_item)
            self._sync_parent_check_states(g_item)

        self._updating_checks = False
        self._update_export_button_label()

    def _filter_tree(self, query: str) -> None:
        q = query.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            g_item = self.tree.topLevelItem(i)
            g_match = q in g_item.text(0).lower()
            any_drum_visible = False
            for j in range(g_item.childCount()):
                d_item = g_item.child(j)
                d_match = g_match or (q in d_item.text(0).lower())
                any_kit_visible = False
                for k in range(d_item.childCount()):
                    k_item = d_item.child(k)
                    k_match = d_match or (q in k_item.text(0).lower())
                    k_item.setHidden(not k_match)
                    if k_match:
                        any_kit_visible = True
                d_item.setHidden(not any_kit_visible)
                if any_kit_visible:
                    any_drum_visible = True
                    if q:
                        d_item.setExpanded(True)
            g_item.setHidden(not any_drum_visible)
            if any_drum_visible and q:
                g_item.setExpanded(True)
        self._update_export_button_label()

    def _checked_kits(self, *, visible_only: bool = False) -> list[DrumKit]:
        kits: list[DrumKit] = []
        for i in range(self.tree.topLevelItemCount()):
            g_item = self.tree.topLevelItem(i)
            if visible_only and g_item.isHidden():
                continue
            for j in range(g_item.childCount()):
                d_item = g_item.child(j)
                if visible_only and d_item.isHidden():
                    continue
                for k in range(d_item.childCount()):
                    k_item = d_item.child(k)
                    if visible_only and k_item.isHidden():
                        continue
                    if k_item.checkState(0) == Qt.CheckState.Checked:
                        kit = k_item.data(0, ROLE_KIT)
                        if isinstance(kit, DrumKit):
                            kits.append(kit)
        return kits

    def _update_export_button_label(self) -> None:
        total = len(self._checked_kits())
        self.btn_export_selected.setText(self._tr("btn_export", count=total))
        self.btn_export_selected.setEnabled(total > 0)

    def _on_tree_selection_changed(self) -> None:
        items = self.tree.selectedItems()
        if not items:
            return
        kit = items[0].data(0, ROLE_KIT)
        if isinstance(kit, DrumKit):
            self.current_kit = kit
            self._render_kit_inspector(kit)

    def _refresh_current_kit_preview(self) -> None:
        if self.current_kit is not None:
            self._render_kit_inspector(self.current_kit)

    def _render_kit_inspector(self, kit: DrumKit) -> None:
        status_txt = "partial" if kit.is_partial else "full 8-slot"
        self.lbl_kit_title.setText(kit.name)
        self.lbl_kit_meta.setText(
            f"Genre: {kit.genre}  ·  Type: {kit.drum_type}  ·  Slots: {kit.sample_count}/8 ({status_txt})  ·  Keys 1–{kit.sample_count} to audition"
        )

        self.slot_table.setRowCount(len(kit.slots))
        for r, slot in enumerate(kit.slots):
            s = slot.sample
            dur = f"{s.duration_sec:.2f}s" if s.duration_sec is not None else "—"
            sr = f"{s.sample_rate / 1000:.1f}k" if s.sample_rate else "—"
            bits = f"{s.bit_depth}b" if s.bit_depth else ""
            audio_info = f"{dur} · {sr} {bits}".strip()

            self.slot_table.setItem(r, 0, QTableWidgetItem(f"[{slot.slot_index + 1}]"))
            self.slot_table.setItem(r, 1, QTableWidgetItem(f"{slot.pitch} / {slot.key_center:.1f}"))
            self.slot_table.setItem(r, 2, QTableWidgetItem(s.filename))
            self.slot_table.setItem(r, 3, QTableWidgetItem(audio_info))
            self.slot_table.setItem(r, 4, QTableWidgetItem(s.top_folder))

            btn = QPushButton(self._tr("btn_play"))
            btn.setObjectName("padPlayBtn")
            btn.setEnabled(self.player.is_supported)
            btn.clicked.connect(lambda _=False, p=s.abs_path: self.player.play(p))
            self.slot_table.setCellWidget(r, 5, btn)

        cfg = self._effective_config()
        exporter = TonverkExporter(cfg.tonverk)
        out_path = exporter.target_path(kit, cfg.paths.output_dir.resolve())
        self.lbl_toml_path.setText(f"Target File Preview: {out_path}")
        try:
            self.toml_preview.setPlainText(exporter.render(kit, out_path))
        except ValueError as exc:
            self.toml_preview.setPlainText(f"# Preview unavailable:\n# {exc}")

    # --------------------------------------------------------------- Export
    def _export_selected(self) -> None:
        if self.snapshot is None:
            return
        kits = self._checked_kits()
        if not kits:
            QMessageBox.information(self, "No Kits Selected", "Check at least one Drum Kit on the left.")
            return

        visible_checked = self._checked_kits(visible_only=True)
        hidden_checked_count = len(kits) - len(visible_checked)
        hidden_note = (
            f"\nNote: {hidden_checked_count} checked kit(s) are currently hidden by your search filter and WILL be included.\n"
            if hidden_checked_count > 0
            else ""
        )

        cfg = self._effective_config()
        reply = QMessageBox.question(
            self,
            "Confirm Tonverk Drum Sets Export",
            f"Write {len(kits)} .eldrum file(s) to:\n\n"
            f"{cfg.paths.output_dir}\n\n"
            f"Layout: {'Grouped by genre' if cfg.tonverk.group_output_by_genre else 'Flat'}\n"
            f"Path Mode: {cfg.tonverk.path_mode}\n"
            f"Overwrite Policy: {cfg.tonverk.overwrite_policy}\n"
            f"Clean ._* after export: {'Yes' if cfg.tonverk.clean_appledouble else 'No'}"
            f"{hidden_note}\nProceed?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._set_busy(True, f"Atomically writing {len(kits)} .eldrum files...")
        self._export_worker = ExportWorker(
            cfg=cfg,
            kits=kits,
            entries=self.snapshot.entries,
            save_catalog_json=self.chk_save_catalog.isChecked(),
            parent=self,
        )
        self._export_worker.finished_ok.connect(self._on_export_done)
        self._export_worker.failed.connect(self._on_export_failed)
        self._export_worker.start()

    def _on_export_done(self, results: list[ExportResult], catalog_path: str, clean_msg: str) -> None:
        written = sum(1 for r in results if r.written)
        skipped = sum(1 for r in results if r.status == "skipped_exists")
        backed_up = sum(1 for r in results if r.status == "backed_up_and_written")
        self._set_busy(False, f"Export complete: {written} written (backed up:{backed_up}, skipped:{skipped})")

        lines = [
            f"Successfully wrote {written} Tonverk Drum Set (.eldrum) files!",
            f"(Backed up & overwritten: {backed_up}, Skipped existing: {skipped})",
            "",
            f"Output: {self.edit_output.text()}",
        ]
        if clean_msg:
            lines.append(f"SD Cleanup: {clean_msg}")
        if catalog_path:
            lines.append(f"Catalog: {catalog_path}")
        QMessageBox.information(self, "Export Complete", "\n".join(lines))

    def _on_export_failed(self, error_msg: str) -> None:
        self._set_busy(False, "Export failed")
        QMessageBox.critical(self, "Export Failed", error_msg)

    # ------------------------------------------------------------ Validator & Full SD Cleaner
    def _start_validate(self) -> None:
        if self._validate_worker is not None and self._validate_worker.isRunning():
            return
        target = Path(self.edit_output.text().strip()).expanduser()
        self._set_busy(True, f"Validating .eldrum links in {target} ...")
        self._validate_worker = ValidateWorker(target, self)
        self._validate_worker.finished_ok.connect(self._on_validate_done)
        self._validate_worker.failed.connect(self._on_validate_failed)
        self._validate_worker.start()

    def _on_validate_done(self, report: ValidationReport) -> None:
        self._set_busy(False, ".eldrum validation complete")
        health_txt = "All Healthy ✓" if report.is_healthy else "Issues Found ⚠"
        self.lbl_val_summary.setText(
            f"{health_txt} · {report.scanned_eldrum_count} .eldrum files · "
            f"{report.total_sample_links} sample links · "
            f"{len(report.broken_links)} broken · "
            f"{len(report.parse_errors)} parse errors · "
            f"{len(report.appledouble_files)} ._* ghosts"
        )

        rows: list[tuple[str, str, str, str]] = []
        for b in report.broken_links:
            rows.append(("Broken Link", b.eldrum_path.name, f"{b.sample_ref} -> {b.resolved_path}", "#E6482E"))
        for p, err in report.parse_errors:
            rows.append(("TOML Error", p.name, err, "#E6482E"))
        for ad in report.appledouble_files:
            rows.append(("macOS ._* Ghost", ad.name, str(ad), "#E5A93C"))

        self.val_table.setRowCount(len(rows))
        for r, (kind, fname, detail, color) in enumerate(rows):
            k_item = QTableWidgetItem(kind)
            k_item.setForeground(QColor(color))
            self.val_table.setItem(r, 0, k_item)
            self.val_table.setItem(r, 1, QTableWidgetItem(fname))
            self.val_table.setItem(r, 2, QTableWidgetItem(detail))

    def _on_validate_failed(self, error_msg: str) -> None:
        self._set_busy(False, "Validation failed")
        QMessageBox.warning(self, "Validation Failed", error_msg)

    def _run_dot_clean_now(self) -> None:
        target = Path(self.edit_output.text().strip()).expanduser()
        ok, msg = clean_appledouble_files(target)
        if ok:
            QMessageBox.information(self, "Ghost Cleanup Complete", msg)
            self._start_validate()
        else:
            QMessageBox.warning(self, "Cleanup Failed", msg)

    def _start_full_sd_clean(self, *, dry_run: bool, eject: bool) -> None:
        if self._clean_worker is not None and self._clean_worker.isRunning():
            return
        sd_root = self._resolve_sd_root()
        if not sd_root.is_dir():
            QMessageBox.warning(self, "SD Card Not Found", f"Tonverk SD root not found:\n{sd_root}")
            return
        if not dry_run:
            eject_note = "\nVolume will be safely ejected if verified clean." if eject else ""
            reply = QMessageBox.question(
                self,
                "Confirm Full SD Card Ghost Cleanup",
                f"Remove all ._* AppleDouble, .DS_Store, and __MACOSX ghost files under:\n\n{sd_root}\n\n"
                f"(.system/ and macOS volume metadata dirs are strictly preserved.){eject_note}\n\nProceed?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        mode = "Auditing" if dry_run else ("Cleaning & Ejecting" if eject else "Cleaning")
        self._set_busy(True, f"{mode} full SD card ghosts at {sd_root} ...")
        self._clean_worker = FullCardCleanWorker(sd_root, dry_run=dry_run, eject=eject, parent=self)
        self._clean_worker.finished_ok.connect(self._on_full_sd_clean_done)
        self._clean_worker.failed.connect(self._on_full_sd_clean_failed)
        self._clean_worker.start()

    def _on_full_sd_clean_done(self, res: GhostCleanResult, eject_res: tuple[bool, str] | None) -> None:
        before = res.before
        mode = "[Dry-Run]" if res.dry_run else ("Verified 0 Left ✓" if res.verified_clean else "Residuals Found ⚠")
        summary = (
            f"Full SD Ghost Check {mode} ({res.root}) · "
            f"Scanned {before.scanned_dirs} dirs / {before.scanned_files} files · "
            f"._*={len(before.appledouble_files)}, .DS_Store={len(before.ds_store_files)}, __MACOSX={len(before.macosx_dirs)}"
        )
        if not res.dry_run:
            summary += f" · Removed: ._*={res.removed_appledouble}, .DS_Store={res.removed_ds_store}, __MACOSX={res.removed_macosx_dirs}"
        if eject_res is not None:
            summary += f" · Eject: {eject_res[1]}"
        self.lbl_val_summary.setText(summary)
        self._set_busy(False, summary)

        rows: list[tuple[str, str, str, str]] = []
        for folder, cnt in before.by_top_folder.items():
            rows.append(("Ghost Cluster", folder, f"{cnt} ghost file(s)/dir(s)", "#E5A93C"))
        for p, err in res.errors:
            rows.append(("Error", p.name, err, "#E6482E"))
        self.val_table.setRowCount(len(rows))
        for r, (kind, fname, detail, color) in enumerate(rows):
            k_item = QTableWidgetItem(kind)
            k_item.setForeground(QColor(color))
            self.val_table.setItem(r, 0, k_item)
            self.val_table.setItem(r, 1, QTableWidgetItem(fname))
            self.val_table.setItem(r, 2, QTableWidgetItem(detail))

    def _on_full_sd_clean_failed(self, error_msg: str) -> None:
        self._set_busy(False, "Full SD cleanup failed")
        QMessageBox.warning(self, "Full SD Cleanup Failed", error_msg)

    # ------------------------------------------------------------ Read-Only SD Health Dashboard
    def _start_health_audit(self) -> None:
        if self._health_worker is not None and self._health_worker.isRunning():
            return
        cfg = self._effective_config()
        self._set_busy(True, "Running read-only Multi Player & Wavefinder SD Health Audit...")
        self._health_worker = HealthAuditWorker(cfg, self)
        self._health_worker.finished_ok.connect(self._on_health_done)
        self._health_worker.failed.connect(self._on_health_failed)
        self._health_worker.start()

    def _on_health_done(self, snap: HealthDashboardSnapshot) -> None:
        parts: list[str] = []
        if snap.multi_report is not None:
            mr = snap.multi_report
            total_mb = mr.total_ram_bytes / (1024 * 1024)
            parts.append(
                f"Multi Player: {len(mr.instruments)} instruments · {total_mb:.1f} MB total · "
                f"NFD={len(mr.nfc_nfd_broken)} · Clipped={len(mr.clipped)} · Large={len(mr.large_files)} · Ref-Lock={len(mr.ref_locked_names)}"
            )
            ranked = sorted(mr.instruments, key=lambda i: (0 if i.issues else 1, -i.total_bytes))
            self.health_multi_table.setRowCount(len(ranked))
            for r, ia in enumerate(ranked):
                mb = ia.total_bytes / (1024 * 1024)
                self.health_multi_table.setItem(r, 0, QTableWidgetItem(ia.rel_dir))
                mb_item = QTableWidgetItem(f"{mb:.1f}")
                if ia.is_large:
                    mb_item.setForeground(QColor("#E6482E"))
                self.health_multi_table.setItem(r, 1, mb_item)
                self.health_multi_table.setItem(r, 2, QTableWidgetItem(f"{ia.zone_count}z / {len(ia.wav_paths)}w"))
                lock_txt = f"LOCK ({ia.ref_match_mode or 'exact'})" if ia.ref_locked else "—"
                self.health_multi_table.setItem(r, 3, QTableWidgetItem(lock_txt))
                diag_txt = "; ".join(ia.issues) if ia.issues else "OK"
                diag_item = QTableWidgetItem(diag_txt)
                diag_item.setForeground(QColor("#E6482E") if ia.issues else QColor("#7AD48F"))
                self.health_multi_table.setItem(r, 4, diag_item)
        else:
            parts.append(f"Multi Player: {snap.multi_error}")
            self.health_multi_table.setRowCount(0)

        if snap.wt_report is not None:
            wr = snap.wt_report
            parts.append(
                f"Wavefinder: {wr.total_valid_wavetables} valid (native={wr.tier_counts.get('native', 0)}, "
                f"decimate={wr.tier_counts.get('decimate', 0)}, missing_suffix={wr.tier_counts.get('missing_suffix', 0)}) · "
                f"Ref-Lock={len(wr.ref_audit.protected_rel_dirs)}"
            )
            rows = list(wr.unique_planned[:200])
            self.health_wt_table.setRowCount(len(rows))
            for r, item in enumerate(rows):
                self.health_wt_table.setItem(r, 0, QTableWidgetItem(item.info.rel_path))
                tier_item = QTableWidgetItem(item.info.tier)
                tier_item.setForeground(
                    QColor("#E6482E")
                    if item.info.tier == "missing_suffix"
                    else (QColor("#E5A93C") if item.info.tier == "decimate" else QColor("#7AD48F"))
                )
                self.health_wt_table.setItem(r, 1, tier_item)
                self.health_wt_table.setItem(
                    r, 2, QTableWidgetItem(f"{item.info.frame_count}f x {item.info.detected_frame_size}")
                )
                self.health_wt_table.setItem(r, 3, QTableWidgetItem(item.dst_rel_path))
        else:
            parts.append(f"Wavefinder: {snap.wt_error}")
            self.health_wt_table.setRowCount(0)

        summary = "  |  ".join(parts)
        self.lbl_health_summary.setText(summary)
        self._set_busy(False, "Read-only SD Health Audit complete")

    def _on_health_failed(self, error_msg: str) -> None:
        self._set_busy(False, "SD Health Audit failed")
        QMessageBox.warning(self, "SD Health Audit Failed", error_msg)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.player.stop()
        for worker in (
            self._scan_worker,
            self._export_worker,
            self._validate_worker,
            self._clean_worker,
            self._health_worker,
        ):
            if worker is not None and worker.isRunning():
                worker.requestInterruption()
                worker.quit()
                worker.wait(2000)
        super().closeEvent(event)


def _resolve_gui_config_with_onboarding(cfg_path: Path) -> Path | None:
    """Ensure a usable config.toml exists before opening MainWindow (zero-config beginner flow)."""
    example_path = cfg_path.parent / "config.example.toml"
    resolved, _created, _status = ensure_config_file(cfg_path, example_path=example_path)
    if resolved is not None:
        return resolved

    lang = resolve_lang(detect_system=True)
    box = QMessageBox()
    box.setWindowTitle(t(lang, "onboarding_title"))
    box.setText(t(lang, "onboarding_msg"))
    box.setIcon(QMessageBox.Icon.Information)
    btn_pick = box.addButton(t(lang, "onboarding_pick_sd"), QMessageBox.ButtonRole.AcceptRole)
    btn_demo = box.addButton(t(lang, "onboarding_demo"), QMessageBox.ButtonRole.ActionRole)
    box.addButton(t(lang, "onboarding_cancel"), QMessageBox.ButtonRole.RejectRole)
    box.exec()

    clicked = box.clickedButton()
    if clicked is btn_pick:
        chosen = QFileDialog.getExistingDirectory(None, t(lang, "onboarding_pick_dialog"))
        if not chosen:
            return None
        return write_config_for_sd_root(cfg_path, Path(chosen), example_path=example_path)
    if clicked is btn_demo:
        sandbox_dir = cfg_path.parent / "sandbox_tonverk"
        return create_demo_sandbox(sandbox_dir)
    return None


def launch_app(config_path: Path | None = None) -> int:
    """Launch the standalone PySide6 desktop application."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Tonverk Sample Manager")
    app.setStyleSheet(SWISS_DARKROOM_QSS)

    cfg_path = config_path or (Path(__file__).resolve().parents[3] / "config.toml")
    resolved_cfg = _resolve_gui_config_with_onboarding(cfg_path)
    if resolved_cfg is None:
        return 0

    window = MainWindow(resolved_cfg)
    window.show()
    return app.exec()
