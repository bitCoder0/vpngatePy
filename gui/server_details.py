"""Details panel for the currently highlighted server."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from core.server_model import PingStatus, Server
from gui.styles import BAD, GOOD
from gui.widgets import StatusPill, make_button, make_card, plain_label
from utils.formatting import (flag_emoji, format_bytes, format_number, format_ping,
                              format_speed, format_uptime)

_STATUS_KIND = {
    PingStatus.ONLINE: "ok",
    PingStatus.TESTING: "busy",
    PingStatus.BLOCKED: "busy",
    PingStatus.TIMEOUT: "error",
    PingStatus.ERROR: "error",
    PingStatus.UNTESTED: "idle",
}


class ServerDetails(QWidget):
    choose_requested = Signal(object)
    favorite_toggled = Signal(object)
    test_requested = Signal(object)

    FIELDS = [
        ("ip", "IP address"),
        ("host", "Hostname"),
        ("actual", "Actual ping"),
        ("reported", "Reported ping"),
        ("speed", "Speed"),
        ("sessions", "Sessions / users"),
        ("uptime", "Uptime"),
        ("traffic", "Total traffic"),
        ("score", "Score"),
        ("config", "OpenVPN config"),
    ]

    def __init__(self, is_favorite, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._is_favorite = is_favorite
        self._server: Optional[Server] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._card = make_card()
        outer.addWidget(self._card)
        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        heading = QLabel("Server details")
        heading.setObjectName("SectionTitle")
        layout.addWidget(heading)

        self._empty = plain_label("Select a server in the table to see its details here.", "Muted")
        self._empty.setWordWrap(True)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setMinimumHeight(120)
        layout.addWidget(self._empty)

        self._body = QWidget()
        self._body.setStyleSheet("background: transparent;")
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        layout.addWidget(self._body)

        top = QHBoxLayout()
        self._country = plain_label("", "BigValue")
        top.addWidget(self._country, 1)
        self._pill = StatusPill("Untested", "idle")
        top.addWidget(self._pill)
        body.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        for r in range(len(self.FIELDS)):
            grid.setRowMinimumHeight(r, 24)
        self._values: dict[str, QLabel] = {}
        for row, (key, title) in enumerate(self.FIELDS):
            name = QLabel(title)
            name.setObjectName("FieldName")
            value = plain_label("—", selectable=True)
            value.setWordWrap(False)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            name.setMinimumHeight(22)
            value.setMinimumHeight(22)
            grid.addWidget(name, row, 0)
            grid.addWidget(value, row, 1)
            self._values[key] = value
        body.addLayout(grid)

        self._detail = plain_label("", "Muted")
        self._detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._detail.setMinimumHeight(20)
        body.addWidget(self._detail)

        self._choose_btn = make_button("Select for connection", "primary", "Use this server in the connection panel")
        body.addWidget(self._choose_btn)
        buttons = QHBoxLayout()
        self._fav_btn = make_button("☆ Favourite")
        self._test_btn = make_button("Test ping")
        buttons.addWidget(self._fav_btn, 1)
        buttons.addWidget(self._test_btn, 1)
        body.addLayout(buttons)

        self._choose_btn.clicked.connect(lambda: self._server and self.choose_requested.emit(self._server))
        self._fav_btn.clicked.connect(lambda: self._server and self.favorite_toggled.emit(self._server))
        self._test_btn.clicked.connect(lambda: self._server and self.test_requested.emit(self._server))

        # Manual-profile section: the values needed to set up a connection by hand
        # (e.g. on the VPN Gate website) plus a copy of the full OpenVPN config.
        manual = QWidget()
        manual.setObjectName("ManualProfile")
        m_layout = QVBoxLayout(manual)
        m_layout.setContentsMargins(0, 0, 0, 0)
        m_layout.setSpacing(8)
        m_head = QLabel("Manual profile")
        m_head.setObjectName("SectionTitle")
        m_layout.addWidget(m_head)
        m_note = plain_label("Values to create a profile manually (e.g. on the VPN Gate site):", "Muted")
        m_note.setWordWrap(True)
        m_layout.addWidget(m_note)
        m_grid = QGridLayout()
        m_grid.setHorizontalSpacing(14)
        m_grid.setVerticalSpacing(6)
        m_grid.setColumnStretch(1, 1)
        self._manual: dict[str, QLabel] = {}
        for row, (key, title) in enumerate(
            [("host", "Host"), ("port", "TCP port"), ("proto", "Protocol"), ("cipher", "Cipher")]
        ):
            name = QLabel(title)
            name.setObjectName("FieldName")
            value = plain_label("—", selectable=True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            m_grid.addWidget(name, row, 0)
            m_grid.addWidget(value, row, 1)
            self._manual[key] = value
        m_layout.addLayout(m_grid)
        self._copy_config_btn = make_button(
            "Copy OpenVPN config", "ghost",
            "Copy the full .ovpn configuration to the clipboard for manual import",
        )
        self._copy_config_btn.clicked.connect(self._copy_config)
        m_layout.addWidget(self._copy_config_btn)
        body.addWidget(manual)
        self._manual_widget = manual

        self.show_server(None)

    # ----------------------------------------------------------------- API
    def show_server(self, server: Optional[Server]) -> None:
        self._server = server
        self._empty.setVisible(server is None)
        self._body.setVisible(server is not None)
        if server is not None:
            self.refresh()

    def current(self) -> Optional[Server]:
        return self._server

    def refresh(self) -> None:
        s = self._server
        if s is None:
            return
        self._country.setText(f"{flag_emoji(s.country_code)}  {s.country}")
        self._pill.set_state(_STATUS_KIND[s.status], s.status.value)
        v = self._values
        v["ip"].setText(s.ip)
        v["host"].setText(s.hostname or "—")
        v["actual"].setText(self._actual_text(s))
        v["reported"].setText(f"{format_ping(s.reported_ping)}  (VPN Gate)")
        v["speed"].setText(f"{format_speed(s.speed_mbps)} Mbps")
        v["sessions"].setText(f"{format_number(s.sessions)} active · {format_number(s.total_users)} total users")
        v["uptime"].setText(format_uptime(s.uptime_ms))
        v["traffic"].setText(format_bytes(s.total_traffic))
        v["score"].setText(format_number(s.score))
        if s.has_config:
            v["config"].setText(f"Available ({s.config_info.summary})")
            v["config"].setStyleSheet(f"color: {GOOD}; background: transparent;")
        else:
            v["config"].setText("Not available")
            v["config"].setStyleSheet(f"color: {BAD}; background: transparent;")
        detail = s.status_detail
        self._detail.setText(detail if len(detail) <= 52 else detail[:50] + "…")
        self._detail.setToolTip(detail)
        self._fav_btn.setText("★ Favourite" if self._is_favorite(s.ip) else "☆ Favourite")
        self._choose_btn.setEnabled(s.has_config)

        tcp = self._tcp_port(s)
        self._manual["host"].setText(s.ip)
        self._manual["port"].setText(str(tcp) if tcp else "—")
        self._manual["proto"].setText("TCP")
        self._manual["cipher"].setText(s.config_info.cipher or "relay default")
        self._copy_config_btn.setEnabled(s.has_config)

    @staticmethod
    def _tcp_port(s: Server) -> Optional[int]:
        port = s.config_info.tcp_port
        if port is not None:
            return port
        endpoints = s.config_info.endpoints
        return endpoints[0].port if endpoints else None

    def _copy_config(self) -> None:
        s = self._server
        if s is None or not s.has_config:
            return
        QGuiApplication.clipboard().setText(s.config)

    @staticmethod
    def _actual_text(s: Server) -> str:
        if s.status == PingStatus.ONLINE:
            return f"{format_ping(s.actual_ping_ms)}  (measured)"
        if s.status == PingStatus.BLOCKED and s.tcp_ms is not None:
            return f"ICMP blocked · TCP {s.tcp_ms:.0f} ms"
        if s.status == PingStatus.TESTING:
            return "Testing…"
        if s.status == PingStatus.UNTESTED:
            return "Not tested yet"
        return s.status.value

    def set_test_enabled(self, enabled: bool) -> None:
        self._test_btn.setEnabled(enabled)
