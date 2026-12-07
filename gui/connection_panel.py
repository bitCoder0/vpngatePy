"""Connection panel: target server, status, duration, public IP and live log."""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget, QFrame)

from core.server_model import Server
from core.vpn_manager import VpnState
from gui.widgets import StatusPill, make_button, make_card, plain_label
from utils.formatting import flag_emoji, format_duration, format_ping

_PILL = {
    VpnState.DISCONNECTED: ("idle", "Disconnected"),
    VpnState.CONNECTING: ("busy", "Connecting…"),
    VpnState.CONNECTED: ("ok", "Connected"),
    VpnState.DISCONNECTING: ("busy", "Disconnecting…"),
}


class ConnectionPanel(QWidget):
    connect_requested = Signal()
    disconnect_requested = Signal()
    restart_admin_requested = Signal()
    settings_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._state = VpnState.DISCONNECTED
        self._target: Optional[Server] = None
        self._connected_at: Optional[float] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = make_card()
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("Connection")
        title.setObjectName("SectionTitle")
        head.addWidget(title, 1)
        self._pill = StatusPill("Disconnected", "idle")
        head.addWidget(self._pill)
        layout.addLayout(head)

        # Environment warning (OpenVPN missing / not admin)
        self._warning = QFrame()
        self._warning.setObjectName("Warning")
        warn_layout = QVBoxLayout(self._warning)
        warn_layout.setContentsMargins(12, 10, 12, 10)
        warn_layout.setSpacing(8)
        self._warning_text = plain_label("")
        self._warning_text.setWordWrap(True)
        warn_layout.addWidget(self._warning_text)
        warn_buttons = QHBoxLayout()
        self._admin_btn = make_button("Restart as Administrator", "danger")
        self._settings_btn = make_button("Open Settings")
        warn_buttons.addWidget(self._admin_btn)
        warn_buttons.addWidget(self._settings_btn)
        warn_buttons.addStretch(1)
        warn_layout.addLayout(warn_buttons)
        layout.addWidget(self._warning)
        self._warning.hide()

        self._target_name = plain_label("No server selected", "BigValue")
        self._target_name.setWordWrap(True)
        layout.addWidget(self._target_name)
        self._target_sub = plain_label("Double-click a server in the table (or use “Select for connection”).", "Muted")
        self._target_sub.setWordWrap(True)
        layout.addWidget(self._target_sub)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self._duration = plain_label("00:00:00")
        self._public_ip = plain_label("—", selectable=True)
        self._message = plain_label("Not connected")
        self._message.setWordWrap(True)
        for row, (name, widget) in enumerate(
            [("Status", self._message), ("Duration", self._duration), ("Public VPN IP", self._public_ip)]
        ):
            label = QLabel(name)
            label.setObjectName("FieldName")
            widget.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(label, row, 0)
            grid.addWidget(widget, row, 1)
        layout.addLayout(grid)

        buttons = QHBoxLayout()
        self._connect_btn = make_button("Connect", "primary")
        self._disconnect_btn = make_button("Disconnect", "danger")
        buttons.addWidget(self._connect_btn, 1)
        buttons.addWidget(self._disconnect_btn, 1)
        layout.addLayout(buttons)

        log_head = QHBoxLayout()
        log_title = QLabel("Connection log")
        log_title.setObjectName("FieldName")
        log_head.addWidget(log_title, 1)
        self._copy_btn = make_button("Copy", "ghost")
        self._clear_btn = make_button("Clear", "ghost")
        log_head.addWidget(self._copy_btn)
        log_head.addWidget(self._clear_btn)
        layout.addLayout(log_head)

        self._log = QPlainTextEdit()
        self._log.setObjectName("LogView")
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(2000)
        self._log.setMinimumHeight(150)
        self._log.setPlaceholderText("OpenVPN output will appear here (secrets are redacted).")
        layout.addWidget(self._log, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

        self._connect_btn.clicked.connect(self.connect_requested)
        self._disconnect_btn.clicked.connect(self.disconnect_requested)
        self._admin_btn.clicked.connect(self.restart_admin_requested)
        self._settings_btn.clicked.connect(self.settings_requested)
        self._clear_btn.clicked.connect(self._log.clear)
        self._copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self._log.toPlainText()))
        self._update_buttons()

    # ------------------------------------------------------------------ API
    def set_target(self, server: Optional[Server]) -> None:
        self._target = server
        if server is None:
            self._target_name.setText("No server selected")
            self._target_sub.setText("Double-click a server in the table (or use “Select for connection”).")
        else:
            self._target_name.setText(f"{flag_emoji(server.country_code)}  {server.country} · {server.display_name}")
            ping = f"{format_ping(server.actual_ping_ms)} measured" if server.actual_ping_ms is not None else "not tested"
            self._target_sub.setText(f"{server.ip} · {ping} · {server.speed_mbps:.1f} Mbps")
        self._update_buttons()

    def refresh_target(self) -> None:
        self.set_target(self._target)

    def set_state(self, state: VpnState, message: str = "") -> None:
        self._state = state
        kind, text = _PILL[state]
        self._pill.set_state(kind, text)
        self._message.setText(message or text)
        if state == VpnState.CONNECTED:
            self._connected_at = time.monotonic()
            self._timer.start()
            self._tick()
        elif state == VpnState.DISCONNECTED:
            self._timer.stop()
            self._connected_at = None
            self._duration.setText("00:00:00")
            self._public_ip.setText("—")
        self._update_buttons()

    def set_public_ip(self, text: str) -> None:
        self._public_ip.setText(text)

    def append_log(self, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self._log.appendPlainText(f"[{stamp}] {line}")

    def set_environment_warning(self, text: str, offer_admin: bool, offer_settings: bool) -> None:
        if not text:
            self._warning.hide()
            return
        self._warning_text.setText(text)
        self._admin_btn.setVisible(offer_admin)
        self._settings_btn.setVisible(offer_settings)
        self._warning.show()

    # ------------------------------------------------------------ internals
    def _tick(self) -> None:
        if self._connected_at is not None:
            self._duration.setText(format_duration(time.monotonic() - self._connected_at))

    def _update_buttons(self) -> None:
        idle = self._state == VpnState.DISCONNECTED
        self._connect_btn.setEnabled(idle and self._target is not None)
        self._disconnect_btn.setEnabled(self._state in (VpnState.CONNECTING, VpnState.CONNECTED))
