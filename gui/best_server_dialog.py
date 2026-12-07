"""Dialog for the optional "Find Best Server" feature. It never connects by itself."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from core.server_model import Server
from core.server_selector import STRATEGY_LABELS, Strategy, rank
from gui.widgets import make_button
from utils.formatting import flag_emoji, format_ping, format_speed


class BestServerDialog(QDialog):
    def __init__(self, servers: list[Server], default_strategy: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._servers = servers
        self._selected: Optional[Server] = None
        self._ranked: list = []
        self.setWindowTitle("Find Best Server")
        self.setMinimumSize(720, 460)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        intro = QLabel(
            "Only servers that passed this application's own connectivity test (status “Online”) are ranked. "
            "Choosing a server here does not connect; you still press Connect yourself."
        )
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        layout.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel("Ranking strategy"))
        self.combo = QComboBox()
        for strategy in Strategy:
            self.combo.addItem(STRATEGY_LABELS[strategy], strategy.value)
        try:
            self.combo.setCurrentIndex(list(Strategy).index(Strategy(default_strategy)))
        except ValueError:
            pass
        row.addWidget(self.combo, 1)
        layout.addLayout(row)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["#", "Country", "IP Address", "Actual ping", "Speed (Mbps)", "Score"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table, 1)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setObjectName("Muted")
        layout.addWidget(self.message)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = make_button("Close")
        self.select_btn = make_button("Select this server", "primary")
        buttons.addWidget(close)
        buttons.addWidget(self.select_btn)
        layout.addLayout(buttons)

        self.combo.currentIndexChanged.connect(self._populate)
        self.table.itemDoubleClicked.connect(lambda _item: self._accept_selection())
        self.select_btn.clicked.connect(self._accept_selection)
        close.clicked.connect(self.reject)
        self._populate()

    # ------------------------------------------------------------------ API
    @property
    def strategy(self) -> str:
        return str(self.combo.currentData())

    @property
    def selected_server(self) -> Optional[Server]:
        return self._selected

    # ------------------------------------------------------------ internals
    def _populate(self) -> None:
        self._ranked = rank(self._servers, Strategy(self.strategy), limit=15)
        self.table.setRowCount(len(self._ranked))
        for r, item in enumerate(self._ranked):
            s = item.server
            values = [str(r + 1), f"{flag_emoji(s.country_code)}  {s.country}", s.ip,
                      format_ping(s.actual_ping_ms), format_speed(s.speed_mbps), f"{s.score:,}"]
            for c, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if c >= 3:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, cell)
        if self._ranked:
            self.table.selectRow(0)
            self.message.setText(f"Showing the top {len(self._ranked)} of the tested, reachable servers.")
        else:
            self.message.setText("No server has passed the connectivity test yet. Run “Test All Pings” first.")
        self.select_btn.setEnabled(bool(self._ranked))

    def _accept_selection(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._ranked):
            self._selected = self._ranked[row].server
            self.accept()
