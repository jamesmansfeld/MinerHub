from __future__ import annotations

import sys
from pathlib import Path
from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPalette,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

BACKGROUND = "#10233F"
WINDOW = "#0C1B31"
SIDEBAR = "#0D2038"
PANEL = "#152C4A"
PANEL_ALT = "#1B3557"
INPUT = "#0E2139"
LOG_BG = "#081525"
BORDER = "#28476C"
BORDER_SOFT = "#1E3A5A"
ACCENT = "#5FD3C6"
ACCENT_HOVER = "#7BE4D8"
ACCENT_PRESSED = "#46B5A9"
HIGHLIGHT = "#F2C86B"
TEXT = "#F4F7FB"
TEXT_MUTED = "#9DB2C9"
DANGER = "#E58A8A"
DANGER_BORDER = "#8F4A4A"
UI_FONT_FAMILIES = ("Arimo", "DejaVu Sans")
BUNDLED_FONT_FILES = (
    "Arimo-Regular.ttf",
    "Arimo-Bold.ttf",
    "DejaVuSans.ttf",
    "DejaVuSans-Bold.ttf",
    "DejaVuSansMono.ttf",
    "DejaVuSansMono-Bold.ttf",
)


def asset_path(name: str) -> Path:
    candidates = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "assets" / name)
    candidates.append(Path(__file__).resolve().parent.parent / "assets" / name)
    for path in candidates:
        if path.is_file():
            return path
    return candidates[-1]


def svg_pixmap(name: str, height: int, scale: int = 1) -> QPixmap:
    renderer = QSvgRenderer(str(asset_path(name)))
    if not renderer.isValid():
        return QPixmap()
    view = renderer.viewBoxF()
    ratio = view.width() / view.height() if view.height() else 1.0
    width = max(1, int(round(height * ratio)))
    pixmap = QPixmap(width * scale, height * scale)
    if scale != 1:
        pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    path = asset_path("minerhub-icon.png")
    icon = QIcon(str(path)) if path.is_file() else QIcon()
    if icon.isNull():
        icon = QIcon(str(asset_path("minerhub-icon.svg")))
    return icon


def build_stylesheet() -> str:
    template = Template(
        """
QWidget {
    color: $TEXT;
    font-size: 13px;
}
QMainWindow, QDialog, QWidget#Central {
    background-color: $WINDOW;
}
QFrame#Header {
    background-color: $BACKGROUND;
    border-bottom: 1px solid $BORDER_SOFT;
}
QFrame#Sidebar {
    background-color: $SIDEBAR;
    border-right: 1px solid $BORDER_SOFT;
}
QFrame#Card {
    background-color: $PANEL;
    border: 1px solid $BORDER_SOFT;
    border-radius: 12px;
}
QFrame#NoticeCard {
    background-color: #1B2F4A;
    border: 1px solid #5A4B2A;
    border-radius: 12px;
}
QLabel#PageTitle {
    font-size: 22px;
    font-weight: 700;
    color: $TEXT;
}
QLabel#PageSubtitle {
    color: $TEXT_MUTED;
    font-size: 13px;
}
QLabel#CardLabel {
    color: $TEXT_MUTED;
    font-size: 11px;
    font-weight: 700;
}
QLabel#BigValue {
    font-size: 24px;
    font-weight: 700;
    color: $TEXT;
}
QLabel#BalanceText {
    color: $TEXT;
    font-size: 15px;
    font-weight: 600;
}
QLabel#CoinName {
    font-size: 28px;
    font-weight: 700;
    color: $TEXT;
}
QLabel#Ticker {
    color: $ACCENT;
    font-size: 14px;
    font-weight: 700;
}
QLabel#MutedText {
    color: $TEXT_MUTED;
}
QLabel#Hint {
    color: $TEXT_MUTED;
    font-size: 12px;
}
QLabel#AccentText {
    color: $ACCENT;
}
QLabel#HighlightText {
    color: $HIGHLIGHT;
}
QLabel#ErrorText {
    color: $DANGER;
}
QLabel#SuccessText {
    color: $ACCENT;
}
QLabel#BadgeRunning {
    background-color: $ACCENT;
    color: $WINDOW;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#BadgeStopped {
    background-color: $PANEL_ALT;
    color: $TEXT_MUTED;
    border: 1px solid $BORDER;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#BadgeWarn {
    background-color: #3B331F;
    color: $HIGHLIGHT;
    border: 1px solid #6B5A2D;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#BadgeDryRun {
    background-color: $HIGHLIGHT;
    color: $BACKGROUND;
    border-radius: 10px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#BadgeLive {
    background-color: $ACCENT;
    color: $BACKGROUND;
    border-radius: 10px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#VersionTag {
    color: $TEXT_MUTED;
    font-size: 11px;
}
QPushButton {
    background-color: $PANEL_ALT;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 8px;
    padding: 8px 16px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #24456E;
    border-color: #3A6090;
}
QPushButton:pressed {
    background-color: #142A48;
}
QPushButton:disabled {
    background-color: #13263F;
    color: #5F7691;
    border-color: #1C3552;
}
QPushButton#PrimaryButton {
    background-color: $ACCENT;
    color: $BACKGROUND;
    border: none;
}
QPushButton#PrimaryButton:hover {
    background-color: $ACCENT_HOVER;
}
QPushButton#PrimaryButton:pressed {
    background-color: $ACCENT_PRESSED;
}
QPushButton#PrimaryButton:disabled {
    background-color: #2C5E5A;
    color: #17312F;
}
QPushButton#DangerButton {
    background-color: transparent;
    color: $DANGER;
    border: 1px solid $DANGER_BORDER;
}
QPushButton#DangerButton:hover {
    background-color: #34202A;
    border-color: $DANGER;
}
QPushButton#DangerButton:disabled {
    background-color: transparent;
    color: #6E5353;
    border-color: #4A3434;
}
QPushButton#PillButton {
    background-color: transparent;
    color: $TEXT_MUTED;
    border: 1px solid $BORDER;
    border-radius: 13px;
    padding: 5px 14px;
    font-weight: 600;
}
QPushButton#PillButton:hover {
    background-color: #24456E;
    color: $TEXT;
}
QPushButton#PillButton:checked {
    background-color: $ACCENT;
    color: $BACKGROUND;
    border-color: $ACCENT;
}
QPushButton#NavButton {
    background-color: transparent;
    color: $TEXT_MUTED;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 0px;
    padding: 12px 18px;
    text-align: left;
    font-size: 14px;
    font-weight: 500;
}
QPushButton#NavButton:hover {
    background-color: #142C4A;
    color: $TEXT;
}
QPushButton#NavButton:checked {
    background-color: #142C4A;
    color: $ACCENT;
    border-left: 3px solid $ACCENT;
    font-weight: 700;
}
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QListWidget {
    background-color: $INPUT;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 7px;
    padding: 7px 10px;
    selection-background-color: $ACCENT;
    selection-color: $BACKGROUND;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QListWidget:focus {
    border: 1px solid $ACCENT;
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    color: $TEXT_MUTED;
    background-color: #0B1B30;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: $PANEL;
    color: $TEXT;
    border: 1px solid $BORDER;
    selection-background-color: #24456E;
    selection-color: $TEXT;
    outline: 0;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 16px;
    background-color: $PANEL_ALT;
    border: none;
}
QPlainTextEdit#LogView {
    background-color: $LOG_BG;
    border: 1px solid $BORDER_SOFT;
    font-family: "DejaVu Sans Mono", "JetBrains Mono", monospace;
    font-size: 12px;
    color: #D7E5F2;
}
QPlainTextEdit#ActionOutput {
    background-color: #0F2238;
    border: 1px solid $BORDER_SOFT;
    font-family: "DejaVu Sans Mono", "JetBrains Mono", monospace;
    font-size: 12px;
    color: #CFE0EF;
}
QTableWidget#PortfolioTable {
    background-color: $INPUT;
    alternate-background-color: $INPUT;
    color: $TEXT;
    gridline-color: $BORDER_SOFT;
    border: 1px solid $BORDER_SOFT;
    border-radius: 10px;
    selection-background-color: $PANEL_ALT;
    selection-color: $TEXT;
}
QTableWidget#PortfolioTable::item {
    padding: 8px;
    border: none;
}
QTableWidget#PortfolioTable QHeaderView::section {
    background-color: $PANEL;
    color: $TEXT_MUTED;
    border: none;
    border-bottom: 1px solid $BORDER_SOFT;
    padding: 8px;
    font-size: 11px;
    font-weight: 700;
}
QTableCornerButton::section {
    background-color: $PANEL;
    border: none;
}
QListWidget#CoinList {
    background-color: $INPUT;
    border: 1px solid $BORDER_SOFT;
    border-radius: 10px;
    padding: 6px;
    outline: 0;
}
QListWidget#CoinList::item {
    padding: 10px 12px;
    border-radius: 7px;
    color: $TEXT;
}
QListWidget#CoinList::item:hover {
    background-color: #142C4A;
}
QListWidget#CoinList::item:selected {
    background-color: $PANEL_ALT;
    color: $ACCENT;
}
QCheckBox {
    color: $TEXT;
    spacing: 8px;
}
QScrollArea#PageScroll {
    background: transparent;
    border: none;
}
QScrollArea#PageScroll > QWidget > QWidget {
    background: transparent;
}
QWidget#DashboardContent {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $BORDER;
    min-height: 24px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #3A6090;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $BORDER;
    min-width: 24px;
    border-radius: 4px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
QToolTip {
    background-color: $PANEL;
    color: $TEXT;
    border: 1px solid $BORDER;
    padding: 4px 6px;
}
QMessageBox {
    background-color: $WINDOW;
}
QDialogButtonBox QPushButton {
    min-width: 80px;
}
QFrame#Separator {
    background-color: $BORDER_SOFT;
    max-height: 1px;
    border: none;
}
"""
    )
    return template.substitute(
        BACKGROUND=BACKGROUND,
        WINDOW=WINDOW,
        SIDEBAR=SIDEBAR,
        PANEL=PANEL,
        PANEL_ALT=PANEL_ALT,
        INPUT=INPUT,
        LOG_BG=LOG_BG,
        BORDER=BORDER,
        BORDER_SOFT=BORDER_SOFT,
        ACCENT=ACCENT,
        ACCENT_HOVER=ACCENT_HOVER,
        ACCENT_PRESSED=ACCENT_PRESSED,
        HIGHLIGHT=HIGHLIGHT,
        TEXT=TEXT,
        TEXT_MUTED=TEXT_MUTED,
        DANGER=DANGER,
        DANGER_BORDER=DANGER_BORDER,
    )


def install_bundled_fonts() -> None:
    for filename in BUNDLED_FONT_FILES:
        path = asset_path(f"fonts/{filename}")
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    install_bundled_fonts()
    font = QFont(app.font())
    if len(UI_FONT_FAMILIES) > 1:
        font.setFamilies(list(UI_FONT_FAMILIES))
    else:
        font.setFamily(UI_FONT_FAMILIES[0])
    app.setFont(font)
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(WINDOW))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(INPUT))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(PANEL))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(PANEL_ALT))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(HIGHLIGHT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(BACKGROUND))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(PANEL))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_MUTED))
    palette.setColor(QPalette.ColorRole.Mid, QColor(BORDER))
    palette.setColor(QPalette.ColorRole.Dark, QColor(WINDOW))
    palette.setColor(QPalette.ColorRole.Light, QColor(PANEL_ALT))
    app.setPalette(palette)
    app.setStyleSheet(build_stylesheet())
    app.setWindowIcon(app_icon())
