"""Swiss International Darkroom QSS theme for Tonverk Sample Manager."""

SWISS_DARKROOM_QSS = """
QMainWindow, QDialog {
    background-color: #101114;
    color: #EAECEF;
    font-family: -apple-system, "SF Pro Text", "PingFang TC", "Helvetica Neue", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #EAECEF;
}

/* Header & Toolbar Panels */
QFrame#controlPanel, QFrame#optionsPanel, QFrame#inspectorHeader {
    background-color: #16181D;
    border: 1px solid #262A33;
    border-radius: 2px;
}

QLabel#appTitle {
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 0.8px;
    color: #FFFFFF;
}

QLabel#appSubtitle {
    font-size: 11px;
    color: #8A93A2;
    letter-spacing: 0.4px;
}

QLabel#sectionLabel {
    font-size: 11px;
    font-weight: 600;
    color: #8A93A2;
    letter-spacing: 0.6px;
}

QLabel#kitTitleLabel {
    font-size: 16px;
    font-weight: 700;
    color: #FFFFFF;
}

QLabel#kitMetaLabel {
    font-size: 12px;
    color: #9AA3B2;
}

/* Inputs */
QLineEdit, QComboBox, QSpinBox {
    background-color: #0D0E11;
    border: 1px solid #2C313C;
    border-radius: 2px;
    padding: 5px 8px;
    color: #EAECEF;
    selection-background-color: #E6482E;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #E6482E;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QCheckBox {
    spacing: 6px;
    color: #D2D7E0;
}

QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #3C4250;
    border-radius: 2px;
    background-color: #0D0E11;
}

QCheckBox::indicator:checked {
    background-color: #E6482E;
    border: 1px solid #E6482E;
}

/* Buttons */
QPushButton {
    background-color: #20242C;
    border: 1px solid #323846;
    border-radius: 2px;
    padding: 6px 12px;
    color: #EAECEF;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #2A2F3A;
    border-color: #464E60;
}

QPushButton:pressed {
    background-color: #181B22;
}

QPushButton:disabled {
    color: #5C6474;
    background-color: #17191E;
    border-color: #242830;
}

QPushButton#primaryBtn {
    background-color: #E6482E;
    border: 1px solid #E6482E;
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton#primaryBtn:hover {
    background-color: #F0583F;
    border-color: #F0583F;
}

QPushButton#primaryBtn:pressed {
    background-color: #C93A23;
}

QPushButton#accentBtn {
    background-color: #232A22;
    border: 1px solid #3E7A4B;
    color: #A8E6B4;
    font-weight: 600;
}

QPushButton#accentBtn:hover {
    background-color: #2B3B2A;
    border-color: #56A868;
}

QPushButton#padPlayBtn {
    background-color: #1D2028;
    border: 1px solid #313744;
    padding: 3px 8px;
    font-size: 11px;
    color: #E5A93C;
}

QPushButton#padPlayBtn:hover {
    background-color: #2B261B;
    border-color: #E5A93C;
    color: #FFD17A;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #262A33;
    background-color: #14161B;
    top: -1px;
}

QTabBar::tab {
    background-color: #101114;
    border: 1px solid #262A33;
    border-bottom: none;
    padding: 7px 14px;
    margin-right: 2px;
    color: #8A93A2;
    font-weight: 500;
}

QTabBar::tab:selected {
    background-color: #14161B;
    color: #FFFFFF;
    border-top: 2px solid #E6482E;
}

QTabBar::tab:hover:!selected {
    color: #D2D7E0;
}

/* Tree, Table, Text Views */
QTreeWidget, QTableWidget, QPlainTextEdit {
    background-color: #0E1014;
    border: 1px solid #262A33;
    border-radius: 2px;
    alternate-background-color: #13161C;
    gridline-color: #1E222B;
    selection-background-color: #2D1F20;
    selection-color: #FFFFFF;
}

QTreeWidget::item {
    padding: 4px 2px;
}

QTreeWidget::item:selected, QTableWidget::item:selected {
    background-color: #312022;
    color: #FFFFFF;
}

QHeaderView::section {
    background-color: #16181D;
    color: #8A93A2;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #242832;
    border-bottom: 1px solid #262A33;
    font-size: 11px;
    font-weight: 600;
}

QPlainTextEdit#tomlPreview {
    font-family: "SF Mono", "Menlo", "JetBrains Mono", monospace;
    font-size: 12px;
    color: #D6DCE8;
    background-color: #0B0C0F;
    padding: 8px;
}

/* Splitter */
QSplitter::handle {
    background-color: #1D2028;
}
QSplitter::handle:horizontal {
    width: 4px;
}
QSplitter::handle:vertical {
    height: 4px;
}

/* Status Bar & Progress */
QStatusBar {
    background-color: #14161B;
    border-top: 1px solid #262A33;
    color: #9AA3B2;
}

QProgressBar {
    background-color: #0D0E11;
    border: 1px solid #2C313C;
    border-radius: 2px;
    text-align: center;
    height: 14px;
    font-size: 10px;
}

QProgressBar::chunk {
    background-color: #E6482E;
}

/* Scrollbars */
QScrollBar:vertical {
    background: #0E1014;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #2C313C;
    min-height: 24px;
    border-radius: 2px;
}
QScrollBar::handle:vertical:hover {
    background: #3F4756;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
"""
