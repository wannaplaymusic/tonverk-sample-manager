"""Main PySide6 window for Tonverk Sample Manager (Subtracks Drum Kit Desktop App)."""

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

from ..config import AppConfig, load_config
from ..exporters import ExportResult, TonverkExporter
from ..models import DrumKit
from ..validator import ValidationReport, clean_appledouble_files
from .audio import SampleAuditionPlayer
from .theme import SWISS_DARKROOM_QSS
from .workers import ExportWorker, PipelineSnapshot, ScanWorker, ValidateWorker

ROLE_KIT = Qt.ItemDataRole.UserRole + 1
ROLE_NODE_TYPE = Qt.ItemDataRole.UserRole + 2  # "genre" | "drum" | "kit"


class MainWindow(QMainWindow):
    """Standalone desktop workbench for scanning, auditing, auditioning, and exporting Tonverk Drum Sets."""

    def __init__(self, config_path: Path) -> None:
        super().__init__()
        self.config_path = config_path
        self.cfg: AppConfig = load_config(config_path)
        self.snapshot: PipelineSnapshot | None = None
        self.current_kit: DrumKit | None = None
        self._scan_worker: ScanWorker | None = None
        self._export_worker: ExportWorker | None = None
        self._validate_worker: ValidateWorker | None = None
        self._updating_checks = False
        self.player = SampleAuditionPlayer()

        self.setWindowTitle("Tonverk Sample Manager — Drum Kit Workbench")
        self.resize(1380, 880)
        self.setMinimumSize(1080, 700)

        self._build_ui()
        self._load_cfg_into_ui()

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
                    f"▶ 試聽 Slot {idx + 1} (Pitch {slot.pitch})：{slot.sample.filename}"
                )
                event.accept()
                return
        if key == Qt.Key.Key_Space:
            self.player.stop()
            self.status_label.setText("■ 已停止試聽")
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

        # 1. Top Control Panel (Paths + Primary Actions)
        root_layout.addWidget(self._build_control_panel())

        # 2. Options Strip (Packing + Loop/Dedup + Export Policy)
        root_layout.addWidget(self._build_options_panel())

        # 3. Main Content Tabs
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_workbench_tab(), "Drum Kits 預覽與匯出")
        self.tabs.addTab(self._build_genre_audit_tab(), "樂風資料夾對應")
        self.tabs.addTab(self._build_loops_tab(), "Loops 已隔離")
        self.tabs.addTab(self._build_unclassified_tab(), "非鼓類 / 未分類")
        self.tabs.addTab(self._build_validator_tab(), "SD 卡 .eldrum 健檢")
        root_layout.addWidget(self.tabs, stretch=1)

        # 4. Status Bar
        status_bar = QStatusBar()
        self.setStatusBar(status_bar)
        self.status_label = QLabel(
            "就緒 — 點擊「掃描預覽 (Dry-Run)」；選取 Kit 後可按鍵盤 1–8 直接試聽各 Slot，Space 停止"
        )
        status_bar.addWidget(self.status_label, stretch=1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(180)
        self.progress_bar.setVisible(False)
        status_bar.addPermanentWidget(self.progress_bar)

        self.btn_open_output = QPushButton("在 Finder 開啟輸出資料夾")
        self.btn_open_output.clicked.connect(self._open_output_in_finder)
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
        lbl_title = QLabel("TONVERK SAMPLE MANAGER")
        lbl_title.setObjectName("appTitle")
        lbl_sub = QLabel(
            "PHASE 1.5 · 4-SIGNAL LOOP FILTER · DEDUP · ATOMIC EXPORT · SD HEALTH CHECK"
        )
        lbl_sub.setObjectName("appSubtitle")
        title_box.addWidget(lbl_title)
        title_box.addWidget(lbl_sub)
        top_row.addLayout(title_box)
        top_row.addStretch()

        self.btn_open_cfg = QPushButton("編輯 config.toml")
        self.btn_open_cfg.clicked.connect(self._open_config_file)
        self.btn_reload_cfg = QPushButton("重新載入設定")
        self.btn_reload_cfg.clicked.connect(self._reload_config)
        top_row.addWidget(self.btn_open_cfg)
        top_row.addWidget(self.btn_reload_cfg)
        layout.addLayout(top_row)

        path_row = QHBoxLayout()
        path_row.setSpacing(8)

        lbl_src = QLabel("來源 Sample 目錄:")
        lbl_src.setObjectName("sectionLabel")
        self.edit_source = QLineEdit()
        self.edit_source.setPlaceholderText("/Volumes/TONVERK/Samples")
        btn_src = QPushButton("選擇...")
        btn_src.clicked.connect(self._browse_source)

        lbl_out = QLabel("輸出 Drum Sets 目錄:")
        lbl_out.setObjectName("sectionLabel")
        self.edit_output = QLineEdit()
        self.edit_output.setPlaceholderText("/Volumes/TONVERK/User/Drum Sets")
        self.edit_output.textChanged.connect(self._refresh_current_kit_preview)
        btn_out = QPushButton("選擇...")
        btn_out.clicked.connect(self._browse_output)

        self.btn_scan = QPushButton("掃描預覽 (Dry-Run)")
        self.btn_scan.setObjectName("primaryBtn")
        self.btn_scan.setMinimumWidth(155)
        self.btn_scan.clicked.connect(self._start_scan)

        path_row.addWidget(lbl_src)
        path_row.addWidget(self.edit_source, stretch=1)
        path_row.addWidget(btn_src)
        path_row.addSpacing(10)
        path_row.addWidget(lbl_out)
        path_row.addWidget(self.edit_output, stretch=1)
        path_row.addWidget(btn_out)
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

        # Row 1: Packing & Audio Intelligence
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        row1.addWidget(QLabel("餘數策略:"))
        self.combo_remainder = QComboBox()
        self.combo_remainder.addItem("保留不足 8 格 (include)", "include")
        self.combo_remainder.addItem("略過不足 8 格 (skip)", "skip")
        self.combo_remainder.currentIndexChanged.connect(self._on_remainder_changed)
        row1.addWidget(self.combo_remainder)

        row1.addWidget(QLabel("最少:"))
        self.spin_min_partial = QSpinBox()
        self.spin_min_partial.setRange(1, 8)
        self.spin_min_partial.setValue(1)
        row1.addWidget(self.spin_min_partial)

        row1.addSpacing(6)
        self.chk_filter_loops = QCheckBox("4 重訊號過濾 Loop")
        self.chk_filter_loops.setToolTip(
            "結合資料夾/BPM 語意 + WAV ACID/SMPL Chunk + 音色動態時長 + PCM 多峰值包絡線偵測"
        )
        self.chk_dedup = QCheckBox("自動去重 (WAV Hash)")
        self.chk_group_genre = QCheckBox("依樂風分資料夾 (<樂風>/)")
        self.chk_group_genre.stateChanged.connect(self._refresh_current_kit_preview)
        row1.addWidget(self.chk_filter_loops)
        row1.addWidget(self.chk_dedup)
        row1.addWidget(self.chk_group_genre)
        row1.addStretch()

        self.btn_export_selected = QPushButton("匯出勾選 Kits (0)")
        self.btn_export_selected.setObjectName("accentBtn")
        self.btn_export_selected.setEnabled(False)
        self.btn_export_selected.clicked.connect(self._export_selected)
        row1.addWidget(self.btn_export_selected)

        # Row 2: Path Mode + Safety Controls
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        row2.addWidget(QLabel("路徑模式:"))
        self.combo_path_mode = QComboBox()
        self.combo_path_mode.addItem("自動計算相對路徑 (relative_to_output)", "relative_to_output")
        self.combo_path_mode.addItem("自訂前綴 (prefix_override)", "prefix_override")
        self.combo_path_mode.currentIndexChanged.connect(self._on_path_mode_changed)
        row2.addWidget(self.combo_path_mode)

        self.edit_prefix = QLineEdit()
        self.edit_prefix.setFixedWidth(160)
        self.edit_prefix.setPlaceholderText("../../../Samples")
        self.edit_prefix.textChanged.connect(self._refresh_current_kit_preview)
        row2.addWidget(self.edit_prefix)

        row2.addSpacing(6)
        row2.addWidget(QLabel("覆寫保護:"))
        self.combo_overwrite = QComboBox()
        self.combo_overwrite.addItem("備份舊檔後覆寫 (backup)", "backup")
        self.combo_overwrite.addItem("略過既有檔案 (skip)", "skip")
        self.combo_overwrite.addItem("直接覆寫 (overwrite)", "overwrite")
        row2.addWidget(self.combo_overwrite)

        self.chk_dot_clean = QCheckBox("匯出後清理 ._* 檔")
        self.chk_save_catalog = QCheckBox("同步儲存 catalog.json")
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

        # ---- Left Pane ----
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(6)

        filter_row = QHBoxLayout()
        self.edit_filter = QLineEdit()
        self.edit_filter.setPlaceholderText("搜尋樂風、鼓音色或 Kit 名稱...")
        self.edit_filter.textChanged.connect(self._filter_tree)
        btn_check_all = QPushButton("全選")
        btn_check_all.clicked.connect(lambda: self._set_all_checked(True))
        btn_uncheck_all = QPushButton("全不選")
        btn_uncheck_all.clicked.connect(lambda: self._set_all_checked(False))
        filter_row.addWidget(self.edit_filter, stretch=1)
        filter_row.addWidget(btn_check_all)
        filter_row.addWidget(btn_uncheck_all)
        left_layout.addLayout(filter_row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["樂風 / 鼓音色 / Drum Kit", "數量"])
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection_changed)
        self.tree.itemChanged.connect(self._on_tree_item_changed)
        left_layout.addWidget(self.tree, stretch=1)

        # ---- Right Pane ----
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
        self.lbl_kit_title = QLabel("尚未選擇 Drum Kit")
        self.lbl_kit_title.setObjectName("kitTitleLabel")
        self.lbl_kit_meta = QLabel(
            "執行「掃描預覽」後，點選左側任一 Kit 檢視；支援鍵盤 1–8 快速敲擊試聽、Space 停止。"
        )
        self.lbl_kit_meta.setObjectName("kitMetaLabel")
        meta_col.addWidget(self.lbl_kit_title)
        meta_col.addWidget(self.lbl_kit_meta)
        h_layout.addLayout(meta_col, stretch=1)

        self.btn_stop_audio = QPushButton("■ 停止試聽 (Space)")
        self.btn_stop_audio.clicked.connect(self.player.stop)
        h_layout.addWidget(self.btn_stop_audio)
        right_layout.addWidget(header)

        right_splitter = QSplitter(Qt.Orientation.Vertical)

        # 8-Slot Table (now with Duration / Sample Rate column)
        self.slot_table = QTableWidget(0, 6)
        self.slot_table.setHorizontalHeaderLabels(
            ["Slot", "Pitch / Key", "檔名", "音訊資訊", "來源資料夾", "試聽"]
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
        self.lbl_toml_path = QLabel("目標檔案預覽：—")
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

        hint = QLabel(
            "檢視每個資料夾（含 container_folders 二層展開結果）被歸類至哪個樂風。如需調整，請點上方「編輯 config.toml」後按「重新載入設定」。"
        )
        hint.setObjectName("kitMetaLabel")
        layout.addWidget(hint)

        self.genre_table = QTableWidget(0, 3)
        self.genre_table.setHorizontalHeaderLabels(["歸類樂風", "狀態", "來源資料夾"])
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

        self.lbl_loops_info = QLabel("尚未掃描。")
        self.lbl_loops_info.setObjectName("kitMetaLabel")
        layout.addWidget(self.lbl_loops_info)

        self.loops_table = QTableWidget(0, 5)
        self.loops_table.setHorizontalHeaderLabels(
            ["樂風", "時長", "判定依據（4 重訊號）", "相對路徑", "試聽"]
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

        self.lbl_unclassified_info = QLabel("尚未掃描。")
        self.lbl_unclassified_info.setObjectName("kitMetaLabel")
        layout.addWidget(self.lbl_unclassified_info)

        self.unclassified_table = QTableWidget(0, 3)
        self.unclassified_table.setHorizontalHeaderLabels(["樂風", "相對路徑", "試聽"])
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
        self.btn_run_validate = QPushButton("立即檢查輸出目錄所有 .eldrum 連結")
        self.btn_run_validate.setObjectName("primaryBtn")
        self.btn_run_validate.clicked.connect(self._start_validate)

        self.btn_run_dot_clean = QPushButton("清理輸出目錄 ._* 幽靈檔 (dot_clean)")
        self.btn_run_dot_clean.clicked.connect(self._run_dot_clean_now)

        self.lbl_val_summary = QLabel("尚未執行健檢。")
        self.lbl_val_summary.setObjectName("kitMetaLabel")
        bar.addWidget(self.btn_run_validate)
        bar.addWidget(self.btn_run_dot_clean)
        bar.addSpacing(10)
        bar.addWidget(self.lbl_val_summary, stretch=1)
        layout.addLayout(bar)

        self.val_table = QTableWidget(0, 3)
        self.val_table.setHorizontalHeaderLabels(["問題類型", ".eldrum 檔案", "詳細資訊 / 遺失路徑"])
        self.val_table.setAlternatingRowColors(True)
        self.val_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.val_table.verticalHeader().setVisible(False)
        hdr = self.val_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.val_table, stretch=1)
        return container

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
            self, "選擇 Sample 來源根目錄", self._default_browse_dir(self.edit_source.text())
        )
        if chosen:
            self.edit_source.setText(chosen)

    def _browse_output(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "選擇 .eldrum 輸出目錄", self._default_browse_dir(self.edit_output.text())
        )
        if chosen:
            self.edit_output.setText(chosen)

    def _open_config_file(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.config_path)))

    def _reload_config(self) -> None:
        try:
            self.cfg = load_config(self.config_path)
            self._load_cfg_into_ui()
            self.status_label.setText(f"已重新載入設定檔：{self.config_path.name}")
        except Exception as exc:
            QMessageBox.critical(self, "設定檔載入失敗", str(exc))

    def _open_output_in_finder(self) -> None:
        out_dir = Path(self.edit_output.text().strip()).expanduser()
        target = out_dir if out_dir.exists() else out_dir.parent
        if target.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        else:
            QMessageBox.information(self, "路徑不存在", f"找不到目錄：\n{out_dir}")

    # ------------------------------------------------------------ Scan Pipeline
    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.btn_scan.setEnabled(not busy)
        self.btn_run_validate.setEnabled(not busy)
        self.btn_export_selected.setEnabled(not busy and self.snapshot is not None)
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
        self._set_busy(True, f"正在掃描、分析 WAV 與分類：{cfg.paths.source_root} ...")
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

        self.tabs.setTabText(2, f"Loops 已隔離 ({len(report.loop_samples)})")
        self._set_busy(
            False,
            f"掃描完成：{len(snapshot.entries):,} 音檔 · "
            f"{len(snapshot.genre_folders)} 樂風 · "
            f"{packed_samples:,} 鼓音色 → {len(report.kits)} Kits (滿格:{full_kits}/未滿:{partial_kits}) · "
            f"已隔離 {len(report.loop_samples)} Loops · 去重 {len(report.duplicate_samples)}",
        )
        self._update_export_button_label()

    def _on_scan_failed(self, error_msg: str) -> None:
        self._set_busy(False, "掃描失敗")
        QMessageBox.warning(self, "掃描失敗", error_msg)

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
                d_item = QTreeWidgetItem(
                    [drum_type, f"{sample_total} samples · {len(kits)} kits"]
                )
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
                    k_item.setForeground(
                        1, QColor("#E5A93C") if kit.is_partial else QColor("#7AD48F")
                    )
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
            rows.append((genre, "已納入", ", ".join(folders)))
        for folder in snapshot.excluded_folders:
            rows.append(("—", "已排除", folder))

        self.genre_table.setRowCount(len(rows))
        for r, (genre, status, folders) in enumerate(rows):
            self.genre_table.setItem(r, 0, QTableWidgetItem(genre))
            st_item = QTableWidgetItem(status)
            st_item.setForeground(
                QColor("#7AD48F") if status == "已納入" else QColor("#8A93A2")
            )
            self.genre_table.setItem(r, 1, st_item)
            self.genre_table.setItem(r, 2, QTableWidgetItem(folders))

    def _populate_loops(self, snapshot: PipelineSnapshot) -> None:
        loops = snapshot.report.loop_samples
        max_show = 400
        shown = loops[:max_show]
        self.lbl_loops_info.setText(
            f"四重訊號精準偵測器共隔離 {len(loops):,} 個 Loop 音檔（不會混入 One-Shot Drum Kits；此表最多顯示前 {max_show} 筆供試聽確認）。"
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
            btn = QPushButton("▶ 試聽")
            btn.setObjectName("padPlayBtn")
            btn.clicked.connect(lambda _=False, p=entry.abs_path: self.player.play(p))
            self.loops_table.setCellWidget(r, 4, btn)

    def _populate_unclassified(self, snapshot: PipelineSnapshot) -> None:
        samples = snapshot.report.unclassified_samples
        max_show = 400
        shown = samples[:max_show]
        self.lbl_unclassified_info.setText(
            f"共 {len(samples):,} 個音檔未符合鼓音色關鍵字（例如 Bass、Synth、Pads、Stab、FX 等；此表最多顯示前 {max_show} 筆）。"
        )
        self.unclassified_table.setRowCount(len(shown))
        for r, entry in enumerate(shown):
            self.unclassified_table.setItem(r, 0, QTableWidgetItem(entry.genre or "—"))
            self.unclassified_table.setItem(r, 1, QTableWidgetItem(entry.rel_path))
            btn = QPushButton("▶ 試聽")
            btn.setObjectName("padPlayBtn")
            btn.clicked.connect(lambda _=False, p=entry.abs_path: self.player.play(p))
            self.unclassified_table.setCellWidget(r, 2, btn)

    # ------------------------------------------------------ Tree & Selection
    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating_checks or column != 0:
            return
        self._updating_checks = True
        state = item.checkState(0)

        def _set_children(node: QTreeWidgetItem, st: Qt.CheckState) -> None:
            for i in range(node.childCount()):
                ch = node.child(i)
                ch.setCheckState(0, st)
                _set_children(ch, st)

        if state in (Qt.CheckState.Checked, Qt.CheckState.Unchecked):
            _set_children(item, state)

        parent = item.parent()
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

        self._updating_checks = False
        self._update_export_button_label()

    def _set_all_checked(self, checked: bool) -> None:
        self._updating_checks = True
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked

        def _walk(node: QTreeWidgetItem) -> None:
            node.setCheckState(0, state)
            for i in range(node.childCount()):
                _walk(node.child(i))

        for i in range(self.tree.topLevelItemCount()):
            _walk(self.tree.topLevelItem(i))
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

    def _checked_kits(self) -> list[DrumKit]:
        kits: list[DrumKit] = []
        for i in range(self.tree.topLevelItemCount()):
            g_item = self.tree.topLevelItem(i)
            for j in range(g_item.childCount()):
                d_item = g_item.child(j)
                for k in range(d_item.childCount()):
                    k_item = d_item.child(k)
                    if k_item.checkState(0) == Qt.CheckState.Checked:
                        kit = k_item.data(0, ROLE_KIT)
                        if isinstance(kit, DrumKit):
                            kits.append(kit)
        return kits

    def _update_export_button_label(self) -> None:
        count = len(self._checked_kits())
        self.btn_export_selected.setText(f"匯出勾選 Kits ({count})")
        self.btn_export_selected.setEnabled(count > 0)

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
        status_txt = "未滿 8 格" if kit.is_partial else "完整 8 格"
        self.lbl_kit_title.setText(kit.name)
        self.lbl_kit_meta.setText(
            f"樂風：{kit.genre}  ·  類別：{kit.drum_type}  ·  音色數：{kit.sample_count}/8（{status_txt}）  ·  快捷鍵：1–{kit.sample_count} 試聽"
        )

        self.slot_table.setRowCount(len(kit.slots))
        for r, slot in enumerate(kit.slots):
            s = slot.sample
            dur = f"{s.duration_sec:.2f}s" if s.duration_sec is not None else "—"
            sr = f"{s.sample_rate / 1000:.1f}k" if s.sample_rate else "—"
            bits = f"{s.bit_depth}b" if s.bit_depth else ""
            audio_info = f"{dur} · {sr} {bits}".strip()

            self.slot_table.setItem(r, 0, QTableWidgetItem(f"[{slot.slot_index + 1}]"))
            self.slot_table.setItem(
                r, 1, QTableWidgetItem(f"{slot.pitch} / {slot.key_center:.1f}")
            )
            self.slot_table.setItem(r, 2, QTableWidgetItem(s.filename))
            self.slot_table.setItem(r, 3, QTableWidgetItem(audio_info))
            self.slot_table.setItem(r, 4, QTableWidgetItem(s.top_folder))

            btn = QPushButton("▶ 試聽")
            btn.setObjectName("padPlayBtn")
            btn.setEnabled(self.player.is_supported)
            btn.clicked.connect(lambda _=False, p=s.abs_path: self.player.play(p))
            self.slot_table.setCellWidget(r, 5, btn)

        cfg = self._effective_config()
        exporter = TonverkExporter(cfg.tonverk)
        out_path = exporter.target_path(kit, cfg.paths.output_dir.resolve())
        self.lbl_toml_path.setText(f"目標檔案預覽：{out_path}")
        self.toml_preview.setPlainText(exporter.render(kit, out_path))

    # --------------------------------------------------------------- Export
    def _export_selected(self) -> None:
        if self.snapshot is None:
            return
        kits = self._checked_kits()
        if not kits:
            QMessageBox.information(self, "沒有勾選項目", "請先在左側勾選至少一個 Drum Kit。")
            return

        cfg = self._effective_config()
        reply = QMessageBox.question(
            self,
            "確認匯出 Tonverk Drum Sets",
            f"即將產生 {len(kits)} 個 .eldrum 檔案至：\n\n"
            f"{cfg.paths.output_dir}\n\n"
            f"目錄結構：{'依樂風分資料夾 (<樂風>/)' if cfg.tonverk.group_output_by_genre else '扁平輸出'}\n"
            f"路徑模式：{cfg.tonverk.path_mode}\n"
            f"覆寫保護：{cfg.tonverk.overwrite_policy}\n"
            f"匯出後 dot_clean：{'是' if cfg.tonverk.clean_appledouble else '否'}\n\n"
            "確定要寫入嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._set_busy(True, f"正在安全寫入 {len(kits)} 個 .eldrum 檔案...")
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

    def _on_export_done(
        self, results: list[ExportResult], catalog_path: str, clean_msg: str
    ) -> None:
        written = sum(1 for r in results if r.written)
        skipped = sum(1 for r in results if r.status == "skipped_exists")
        backed_up = sum(1 for r in results if r.status == "backed_up_and_written")
        self._set_busy(False, f"匯出完成：寫入 {written} 檔（備份覆寫:{backed_up}，略過:{skipped}）")

        lines = [
            f"成功寫入 {written} 個 Tonverk Drum Set (.eldrum) 檔案！",
            f"（備份後覆寫：{backed_up}，略過既有：{skipped}）",
            "",
            f"輸出位置：{self.edit_output.text()}",
        ]
        if clean_msg:
            lines.append(f"macOS 清理：{clean_msg}")
        if catalog_path:
            lines.append(f"索引檔：{catalog_path}")
        QMessageBox.information(self, "匯出完成", "\n".join(lines))

    def _on_export_failed(self, error_msg: str) -> None:
        self._set_busy(False, "匯出失敗")
        QMessageBox.critical(self, "匯出失敗", error_msg)

    # ------------------------------------------------------------ Validator Tab
    def _start_validate(self) -> None:
        if self._validate_worker is not None and self._validate_worker.isRunning():
            return
        target = Path(self.edit_output.text().strip()).expanduser()
        self._set_busy(True, f"正在檢查 {target} 內所有 .eldrum 連結...")
        self._validate_worker = ValidateWorker(target, self)
        self._validate_worker.finished_ok.connect(self._on_validate_done)
        self._validate_worker.failed.connect(self._on_validate_failed)
        self._validate_worker.start()

    def _on_validate_done(self, report: ValidationReport) -> None:
        self._set_busy(False, "SD 卡 .eldrum 健檢完成")
        health_txt = "全部健康 ✓" if report.is_healthy else "發現異常 ⚠"
        self.lbl_val_summary.setText(
            f"{health_txt} · 已檢查 {report.scanned_eldrum_count} 個 .eldrum · "
            f"{report.total_sample_links} 條音檔連結 · "
            f"斷鏈 {len(report.broken_links)} · "
            f"解析錯誤 {len(report.parse_errors)} · "
            f"._* 幽靈檔 {len(report.appledouble_files)}"
        )

        rows: list[tuple[str, str, str, str]] = []
        for b in report.broken_links:
            rows.append(("斷鏈 (遺失音檔)", b.eldrum_path.name, f"{b.sample_ref}  →  {b.resolved_path}", "#E6482E"))
        for p, err in report.parse_errors:
            rows.append(("TOML 解析錯誤", p.name, err, "#E6482E"))
        for ad in report.appledouble_files:
            rows.append(("macOS ._* 幽靈檔", ad.name, str(ad), "#E5A93C"))

        self.val_table.setRowCount(len(rows))
        for r, (kind, fname, detail, color) in enumerate(rows):
            k_item = QTableWidgetItem(kind)
            k_item.setForeground(QColor(color))
            self.val_table.setItem(r, 0, k_item)
            self.val_table.setItem(r, 1, QTableWidgetItem(fname))
            self.val_table.setItem(r, 2, QTableWidgetItem(detail))

    def _on_validate_failed(self, error_msg: str) -> None:
        self._set_busy(False, "健檢失敗")
        QMessageBox.warning(self, "健檢失敗", error_msg)

    def _run_dot_clean_now(self) -> None:
        target = Path(self.edit_output.text().strip()).expanduser()
        ok, msg = clean_appledouble_files(target)
        if ok:
            QMessageBox.information(self, "macOS ._* 清理完成", msg)
            self._start_validate()
        else:
            QMessageBox.warning(self, "清理失敗", msg)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.player.stop()
        for worker in (self._scan_worker, self._export_worker, self._validate_worker):
            if worker is not None and worker.isRunning():
                worker.requestInterruption()
                worker.quit()
                worker.wait(2000)
        super().closeEvent(event)


def launch_app(config_path: Path | None = None) -> int:
    """Launch the standalone PySide6 desktop application."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Tonverk Sample Manager")
    app.setStyleSheet(SWISS_DARKROOM_QSS)

    cfg_path = config_path or (Path(__file__).resolve().parents[3] / "config.toml")
    window = MainWindow(cfg_path)
    window.show()
    return app.exec()
