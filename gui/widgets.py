"""Small reusable widgets."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QWidget


class StatusPill(QLabel):
    """Rounded status indicator. ``kind`` is one of idle / busy / ok / error."""

    def __init__(self, text: str = "", kind: str = "idle", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Pill")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.set_state(kind, text)

    def set_state(self, kind: str, text: str) -> None:
        self.setText(text)
        self.setProperty("kind", kind)
        self.style().unpolish(self)
        self.style().polish(self)


def make_button(text: str, variant: str = "", tooltip: str = "") -> QPushButton:
    button = QPushButton(text)
    if variant:
        button.setProperty("variant", variant)
    if tooltip:
        button.setToolTip(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def make_card(parent: Optional[QWidget] = None) -> QFrame:
    card = QFrame(parent)
    card.setObjectName("Card")
    return card


def plain_label(text: str = "", object_name: str = "", selectable: bool = False) -> QLabel:
    """A label that never interprets server-supplied text as rich text/HTML."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if object_name:
        label.setObjectName(object_name)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label
