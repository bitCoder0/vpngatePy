"""Dark theme (palette + QSS) and colour helpers."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication

from core.server_model import PingStatus
from utils.settings import app_data_dir

BG = "#0e1319"
SURFACE = "#151b24"
SURFACE_ALT = "#1a212c"
SURFACE_HOVER = "#212a37"
BORDER = "#263040"
TEXT = "#e6ebf2"
MUTED = "#8b97a8"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#5a98f8"
GOOD = "#34d399"
WARN = "#fbbf24"
BAD = "#f87171"


def qcolor(value: str) -> QColor:
    return QColor(value)


# ---------------------------------------------------------- semantic colours
def ping_color(ms: Optional[float]) -> QColor:
    if ms is None:
        return qcolor(MUTED)
    if ms <= 60:
        return qcolor(GOOD)
    if ms <= 150:
        return qcolor(WARN)
    return qcolor(BAD)


def speed_color(mbps: float) -> QColor:
    if mbps >= 50:
        return qcolor(GOOD)
    if mbps >= 15:
        return qcolor(TEXT)
    return qcolor(MUTED)


def status_color(status: PingStatus) -> QColor:
    return qcolor({
        PingStatus.ONLINE: GOOD,
        PingStatus.TESTING: ACCENT_HOVER,
        PingStatus.UNTESTED: MUTED,
        PingStatus.TIMEOUT: BAD,
        PingStatus.BLOCKED: WARN,
        PingStatus.ERROR: BAD,
    }[status])


# --------------------------------------------------------------------- icons
def _make_icons() -> dict[str, str]:
    """Render the small chevron/check glyphs used by QSS into PNG files."""
    target = app_data_dir() / "icons"
    target.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}

    def draw(name: str, size: int, colour: str, points: list[tuple[float, float]], width: float) -> None:
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(colour), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        for a, b in zip(points, points[1:]):
            painter.drawLine(QPointF(*a), QPointF(*b))
        painter.end()
        file = target / f"{name}.png"
        image.save(str(file))
        paths[name] = file.as_posix()

    draw("chevron", 12, MUTED, [(2.5, 4.5), (6, 8), (9.5, 4.5)], 1.8)
    draw("check", 14, "#ffffff", [(3, 7.5), (6, 10.5), (11, 4)], 2.0)
    return paths


def build_stylesheet(icons: dict[str, str]) -> str:
    return f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 13px; }}
QWidget {{ background: {BG}; color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: {SURFACE_ALT}; color: {TEXT}; border: 1px solid {BORDER}; padding: 6px; }}

QFrame#Header {{ background: {SURFACE}; border-bottom: 1px solid {BORDER}; }}
QFrame#FilterBar {{ background: {BG}; }}
QFrame#Card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#Card QLabel {{ background: transparent; }}
QFrame#Notice {{ background: #2a2410; border: 1px solid #5c4a14; border-radius: 8px; }}
QFrame#Notice QLabel {{ color: #f3d98b; }}
QFrame#Warning {{ background: #2b1717; border: 1px solid #6b2a2a; border-radius: 8px; }}
QFrame#Warning QLabel {{ color: #f7b4b4; }}

QLabel#Title {{ font-size: 20px; font-weight: 700; }}
QLabel#Subtitle, QLabel#Muted {{ color: {MUTED}; }}
QLabel#SectionTitle {{ font-size: 14px; font-weight: 600; }}
QLabel#BigValue {{ font-size: 17px; font-weight: 600; }}
QLabel#FieldName {{ color: {MUTED}; }}
QLabel#EmptyState {{ color: {MUTED}; font-size: 14px; background: transparent; padding: 24px; }}

QLabel#Pill {{ border-radius: 11px; padding: 4px 12px; font-weight: 600; background: {SURFACE_ALT}; color: {MUTED}; border: 1px solid {BORDER}; }}
QLabel#Pill[kind="ok"] {{ background: rgba(52,211,153,0.14); color: {GOOD}; border: 1px solid rgba(52,211,153,0.45); }}
QLabel#Pill[kind="busy"] {{ background: rgba(251,191,36,0.12); color: {WARN}; border: 1px solid rgba(251,191,36,0.45); }}
QLabel#Pill[kind="error"] {{ background: rgba(248,113,113,0.12); color: {BAD}; border: 1px solid rgba(248,113,113,0.45); }}

QPushButton {{ background: {SURFACE_ALT}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 14px; font-weight: 500; }}
QPushButton:hover {{ background: {SURFACE_HOVER}; border-color: #34425a; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: #5b6677; background: {SURFACE}; border-color: {BORDER}; }}
QPushButton[variant="primary"] {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton[variant="primary"]:disabled {{ background: #1d2b46; border-color: #1d2b46; color: #6f7f9b; }}
QPushButton[variant="danger"] {{ background: rgba(248,113,113,0.12); border-color: rgba(248,113,113,0.5); color: {BAD}; }}
QPushButton[variant="danger"]:hover {{ background: rgba(248,113,113,0.22); }}
QPushButton[variant="danger"]:disabled {{ background: {SURFACE}; border-color: {BORDER}; color: #5b6677; }}
QPushButton[variant="ghost"] {{ background: transparent; border-color: transparent; color: {MUTED}; padding: 4px 8px; }}
QPushButton[variant="ghost"]:hover {{ color: {TEXT}; background: {SURFACE_ALT}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 10px; min-height: 20px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({icons['chevron']}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {SURFACE_ALT}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; outline: none; padding: 4px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #3a4558; border-radius: 4px; background: {SURFACE}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({icons['check']}); }}

QTableView {{ background: {SURFACE}; alternate-background-color: #181f2a; border: 1px solid {BORDER}; border-radius: 12px; gridline-color: transparent; outline: none; }}
QTableView::item {{ padding: 4px 8px; border: none; }}
QTableView::item:selected {{ background: rgba(59,130,246,0.30); }}
QTableView::item:hover {{ background: rgba(255,255,255,0.04); }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {SURFACE_ALT}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER}; padding: 9px 8px; font-weight: 600; }}
QHeaderView::section:hover {{ color: {TEXT}; }}
QTableCornerButton::section {{ background: {SURFACE_ALT}; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2b3647; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #3a4860; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #2b3647; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QPlainTextEdit#LogView {{ background: #0a0e13; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px; font-family: "Cascadia Mono", "Consolas", "Menlo", monospace; font-size: 12px; color: #b8c4d6; }}
QPlainTextEdit {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px; }}

QProgressBar {{ background: {SURFACE_ALT}; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}

QStatusBar {{ background: {SURFACE}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ background: transparent; color: {MUTED}; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 10px; }}
QSplitter::handle:vertical {{ height: 10px; }}

QMenu {{ background: {SURFACE_ALT}; border: 1px solid {BORDER}; padding: 6px; border-radius: 8px; }}
QMenu::item {{ padding: 7px 22px; border-radius: 5px; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}
QMessageBox {{ background: {SURFACE}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 10px; margin-top: 14px; padding: 14px 12px 10px 12px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {MUTED}; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    font = QFont("Segoe UI", 10)
    app.setFont(font)

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(SURFACE))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(MUTED))
    app.setPalette(palette)

    app.setStyleSheet(build_stylesheet(_make_icons()))
