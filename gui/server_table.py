"""Server table: model, filter/sort proxy and the view with an empty state."""
from __future__ import annotations

import ipaddress
from typing import Callable, Iterable, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPoint, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QLabel, QMenu, QTableView, QWidget

from core.server_model import STATUS_ORDER, PingStatus, Server
from gui.styles import ping_color, speed_color, status_color
from utils.formatting import flag_emoji, format_number, format_ping, format_speed, format_uptime

COLUMNS = [
    "★", "Country", "IP Address", "Port(s)", "Hostname", "Actual Ping", "Reported Ping",
    "Speed (Mbps)", "Sessions", "Uptime", "Score", "Status",
]
(COL_FAV, COL_COUNTRY, COL_IP, COL_PORT, COL_HOST, COL_PING, COL_REPORTED,
 COL_SPEED, COL_SESSIONS, COL_UPTIME, COL_SCORE, COL_STATUS) = range(len(COLUMNS))

COLUMN_WIDTHS = [40, 190, 130, 110, 170, 120, 140, 140, 100, 90, 90, 130]
NUMERIC_COLUMNS = {COL_PING, COL_REPORTED, COL_SPEED, COL_SESSIONS, COL_UPTIME, COL_SCORE}
SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 1

_CONNECTED_TINT = QColor(52, 211, 153, 40)
_CHOSEN_TINT = QColor(251, 191, 36, 30)


class ServerTableModel(QAbstractTableModel):
    def __init__(self, is_favorite: Callable[[str], bool], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._servers: list[Server] = []
        self._rows: dict[str, int] = {}
        self._is_favorite = is_favorite
        self.connected_ip: Optional[str] = None
        self.chosen_ip: Optional[str] = None

    # ------------------------------------------------------------ structure
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._servers)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(COLUMNS)

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        if role == Qt.ItemDataRole.ToolTipRole:
            return {
                COL_FAV: "Favourite (click a star to toggle)",
                COL_PING: "Latency measured by this application with ICMP ping",
                COL_REPORTED: "Latency reported by VPN Gate (measured from VPN Gate's own location)",
                COL_SPEED: "Speed reported by VPN Gate, in megabits per second",
                COL_STATUS: "Result of this application's connectivity test",
            }.get(section)
        if role == Qt.ItemDataRole.TextAlignmentRole and section in NUMERIC_COLUMNS:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    # ---------------------------------------------------------------- data
    def _display(self, s: Server, col: int) -> str:
        if col == COL_FAV:
            return "★" if self._is_favorite(s.ip) else "☆"
        if col == COL_COUNTRY:
            return f"{flag_emoji(s.country_code)}  {s.country}"
        if col == COL_IP:
            return s.ip
        if col == COL_PORT:
            return s.config_info.summary
        if col == COL_HOST:
            return s.hostname or "—"
        if col == COL_PING:
            return format_ping(s.actual_ping_ms)
        if col == COL_REPORTED:
            return format_ping(s.reported_ping)
        if col == COL_SPEED:
            return format_speed(s.speed_mbps)
        if col == COL_SESSIONS:
            return format_number(s.sessions)
        if col == COL_UPTIME:
            return format_uptime(s.uptime_ms)
        if col == COL_SCORE:
            return format_number(s.score)
        return s.status.value

    def _sort_value(self, s: Server, col: int):
        if col == COL_FAV:
            return 0 if self._is_favorite(s.ip) else 1
        if col == COL_COUNTRY:
            return s.country.lower()
        if col == COL_IP:
            return int(ipaddress.ip_address(s.ip))
        if col == COL_PORT:
            endpoints = s.config_info.endpoints
            return min((e.port for e in endpoints), default=0)
        if col == COL_HOST:
            return s.hostname.lower() or None
        if col == COL_PING:
            return s.actual_ping_ms
        if col == COL_REPORTED:
            return s.reported_ping
        if col == COL_SPEED:
            return s.speed_bps
        if col == COL_SESSIONS:
            return s.sessions
        if col == COL_UPTIME:
            return s.uptime_ms
        if col == COL_SCORE:
            return s.score
        return STATUS_ORDER[s.status]

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._servers)):
            return None
        s = self._servers[index.row()]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(s, col)
        if role == SORT_ROLE:
            return self._sort_value(s, col)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col in NUMERIC_COLUMNS:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if col == COL_FAV:
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == COL_FAV:
                return QColor("#fbbf24") if self._is_favorite(s.ip) else QColor("#5b6677")
            if col == COL_PING:
                return ping_color(s.actual_ping_ms)
            if col == COL_REPORTED:
                return ping_color(s.reported_ping)
            if col == COL_SPEED:
                return speed_color(s.speed_mbps)
            if col == COL_STATUS:
                return status_color(s.status)
            return None
        if role == Qt.ItemDataRole.BackgroundRole:
            if s.ip == self.connected_ip:
                return _CONNECTED_TINT
            if s.ip == self.chosen_ip:
                return _CHOSEN_TINT
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_STATUS and s.status_detail:
                return s.status_detail
            if col == COL_FAV:
                return "Click to toggle favourite"
            if s.ip == self.connected_ip:
                return "Currently connected"
            if s.ip == self.chosen_ip:
                return "Selected for connection"
            return None
        return None

    # ------------------------------------------------------------ mutation
    def set_servers(self, servers: Iterable[Server]) -> None:
        self.beginResetModel()
        self._servers = list(servers)
        self._rows = {s.ip: i for i, s in enumerate(self._servers)}
        self.endResetModel()

    @property
    def servers(self) -> list[Server]:
        return self._servers

    def server_at(self, row: int) -> Optional[Server]:
        return self._servers[row] if 0 <= row < len(self._servers) else None

    def row_of(self, ip: str) -> Optional[int]:
        return self._rows.get(ip)

    def refresh_servers(self, ips: Iterable[str]) -> None:
        """Emit one dataChanged for the span covering all changed rows."""
        rows = [r for r in (self._rows.get(ip) for ip in ips) if r is not None]
        if rows:
            self.dataChanged.emit(self.index(min(rows), 0), self.index(max(rows), len(COLUMNS) - 1))

    def set_connected_ip(self, ip: Optional[str]) -> None:
        old, self.connected_ip = self.connected_ip, ip
        self.refresh_servers([x for x in (old, ip) if x])

    def set_chosen_ip(self, ip: Optional[str]) -> None:
        old, self.chosen_ip = self.chosen_ip, ip
        self.refresh_servers([x for x in (old, ip) if x])


class ServerFilterProxy(QSortFilterProxyModel):
    """Search, country, speed, ping and status filtering plus None-last sorting."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.search = ""
        self.country = ""
        self.min_speed = 0.0
        self.max_ping = 0
        self.hide_unreachable = False
        self.only_tested = False
        self.only_favorites = False
        self._is_favorite: Callable[[str], bool] = lambda ip: False
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def set_favorite_checker(self, checker: Callable[[str], bool]) -> None:
        self._is_favorite = checker

    def set_filters(self, **kwargs) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model: ServerTableModel = self.sourceModel()  # type: ignore[assignment]
        s = model.server_at(source_row)
        if s is None:
            return False
        if self.country and s.country_code != self.country:
            return False
        if self.min_speed and s.speed_mbps < self.min_speed:
            return False
        if self.max_ping and (s.actual_ping_ms is None or s.actual_ping_ms > self.max_ping):
            return False
        if self.hide_unreachable and s.status in (PingStatus.TIMEOUT, PingStatus.ERROR):
            return False
        if self.only_tested and not s.tested:
            return False
        if self.only_favorites and not self._is_favorite(s.ip):
            return False
        if self.search:
            needle = self.search.lower()
            haystack = f"{s.country} {s.country_code} {s.hostname} {s.ip}".lower()
            if needle not in haystack:
                return False
        return True

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        lv = left.data(SORT_ROLE)
        rv = right.data(SORT_ROLE)
        order = self.sortOrder()
        if lv is None and rv is None:
            return False
        # Missing values (e.g. untested ping) always sort to the bottom, in either direction.
        if lv is None:
            return order == Qt.SortOrder.DescendingOrder
        if rv is None:
            return order == Qt.SortOrder.AscendingOrder
        try:
            return lv < rv
        except TypeError:
            return str(lv) < str(rv)


class ServerTable(QTableView):
    current_server_changed = Signal(object)  # Server | None
    server_activated = Signal(object)  # double-click / Enter
    favorite_toggled = Signal(object)
    choose_requested = Signal(object)
    test_selected_requested = Signal()

    def __init__(self, model: ServerTableModel, proxy: ServerFilterProxy, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._model = model
        self._proxy = proxy
        self.setModel(proxy)

        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setSortingEnabled(True)
        self.setWordWrap(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(34)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(36)
        for i, width in enumerate(COLUMN_WIDTHS):
            self.setColumnWidth(i, width)
        header.setSectionResizeMode(COL_FAV, QHeaderView.ResizeMode.Fixed)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)
        self.doubleClicked.connect(self._on_double_click)
        self.clicked.connect(self._on_click)
        self.selectionModel().currentRowChanged.connect(self._on_current_changed)

        self._placeholder = QLabel(self.viewport())
        self._placeholder.setObjectName("EmptyState")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setWordWrap(True)
        self._placeholder.setTextFormat(Qt.TextFormat.PlainText)
        self._placeholder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        for signal in (proxy.rowsInserted, proxy.rowsRemoved, proxy.modelReset, proxy.layoutChanged):
            signal.connect(self._sync_placeholder)
        self._sync_placeholder()

    # ---------------------------------------------------------- placeholder
    def set_placeholder(self, text: str) -> None:
        self._placeholder.setText(text)
        self._sync_placeholder()

    def _sync_placeholder(self, *args) -> None:
        self._placeholder.setVisible(self._proxy.rowCount() == 0 and bool(self._placeholder.text()))
        self._placeholder.setGeometry(self.viewport().rect().adjusted(20, 40, -20, -20))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_placeholder()

    # ------------------------------------------------------------ selection
    def _server_for_index(self, index: QModelIndex) -> Optional[Server]:
        if not index.isValid():
            return None
        return self._model.server_at(self._proxy.mapToSource(index).row())

    def current_server(self) -> Optional[Server]:
        return self._server_for_index(self.currentIndex())

    def selected_servers(self) -> list[Server]:
        result = []
        for index in self.selectionModel().selectedRows():
            server = self._server_for_index(index)
            if server is not None:
                result.append(server)
        return result

    def visible_servers(self) -> list[Server]:
        return [s for s in (self._model.server_at(self._proxy.mapToSource(self._proxy.index(r, 0)).row())
                            for r in range(self._proxy.rowCount())) if s is not None]

    def select_server(self, server: Server) -> bool:
        row = self._model.row_of(server.ip)
        if row is None:
            return False
        proxy_index = self._proxy.mapFromSource(self._model.index(row, 0))
        if not proxy_index.isValid():
            return False
        self.selectRow(proxy_index.row())
        self.setCurrentIndex(proxy_index)
        self.scrollTo(proxy_index, QAbstractItemView.ScrollHint.PositionAtCenter)
        return True

    # --------------------------------------------------------------- events
    def _on_current_changed(self, current: QModelIndex, previous: QModelIndex) -> None:
        self.current_server_changed.emit(self._server_for_index(current))

    def _on_double_click(self, index: QModelIndex) -> None:
        server = self._server_for_index(index)
        if server is not None:
            self.server_activated.emit(server)

    def _on_click(self, index: QModelIndex) -> None:
        if index.column() == COL_FAV:
            server = self._server_for_index(index)
            if server is not None:
                self.favorite_toggled.emit(server)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            server = self.current_server()
            if server is not None:
                self.server_activated.emit(server)
                return
        super().keyPressEvent(event)

    def _show_menu(self, pos: QPoint) -> None:
        index = self.indexAt(pos)
        server = self._server_for_index(index)
        if server is None:
            return
        if not self.selectionModel().isRowSelected(index.row(), QModelIndex()):
            self.selectRow(index.row())
        menu = QMenu(self)
        act_choose = menu.addAction("Select for connection")
        act_fav = menu.addAction("Remove from favourites" if self._model._is_favorite(server.ip) else "Add to favourites")
        menu.addSeparator()
        count = len(self.selected_servers())
        act_test = menu.addAction(f"Test ping ({count} selected)" if count > 1 else "Test ping")
        menu.addSeparator()
        act_ip = menu.addAction("Copy IP address")
        act_host = menu.addAction("Copy hostname")
        act_host.setEnabled(bool(server.hostname))

        chosen = menu.exec(self.viewport().mapToGlobal(pos))
        if chosen is act_choose:
            self.choose_requested.emit(server)
        elif chosen is act_fav:
            self.favorite_toggled.emit(server)
        elif chosen is act_test:
            self.test_selected_requested.emit()
        elif chosen is act_ip:
            QGuiApplication.clipboard().setText(server.ip)
        elif chosen is act_host:
            QGuiApplication.clipboard().setText(server.hostname)
