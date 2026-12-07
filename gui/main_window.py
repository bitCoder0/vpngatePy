"""Main application window: wires the GUI to the API, ping, selection and VPN layers."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSpinBox,
                               QScrollArea, QSplitter, QVBoxLayout, QWidget)

from config.constants import APP_DISPLAY_NAME, APP_VERSION, OPENVPN_DOWNLOAD_URL, PRIVACY_NOTICE
from core.network import fetch_public_ip
from core.ping_manager import PingJob, PingManager
from core.server_model import PingResult, PingStatus, Server
from core.tasks import TaskContext, TaskWorker
from core.vpn_manager import EnvironmentReport, VpnManager, VpnState, check_environment
from core.vpngate_api import FetchResult, fetch_servers
from utils.cache import load_servers, save_servers
from gui.best_server_dialog import BestServerDialog
from gui.connection_panel import ConnectionPanel
from gui.server_details import ServerDetails
from gui.server_table import (COL_COUNTRY, COL_PING, COL_REPORTED, COL_SCORE, COL_SESSIONS, COL_SPEED, COL_UPTIME,
                              ServerFilterProxy, ServerTable, ServerTableModel)
from gui.settings_dialog import SettingsDialog
from gui.widgets import StatusPill, make_button
from utils.formatting import flag_emoji, format_bytes
from utils.logger import get_logger
from utils.settings import Settings
from utils.system import IS_WINDOWS, relaunch_as_admin

log = get_logger("gui")

SORT_OPTIONS = [
    ("Actual ping · lowest first", COL_PING, Qt.SortOrder.AscendingOrder),
    ("Speed · fastest first", COL_SPEED, Qt.SortOrder.DescendingOrder),
    ("Country · A–Z", COL_COUNTRY, Qt.SortOrder.AscendingOrder),
    ("Score · highest first", COL_SCORE, Qt.SortOrder.DescendingOrder),
    ("Uptime · longest first", COL_UPTIME, Qt.SortOrder.DescendingOrder),
    ("Sessions · most first", COL_SESSIONS, Qt.SortOrder.DescendingOrder),
    ("Reported ping · lowest first", COL_REPORTED, Qt.SortOrder.AscendingOrder),
]


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self.servers: list[Server] = []
        self._by_ip: dict[str, Server] = {}
        self._chosen: Optional[Server] = None
        self._tasks: set[TaskWorker] = set()
        self._fetch_task: Optional[TaskWorker] = None
        self._ping_targets: dict[str, Server] = {}
        self._dirty: set[str] = set()
        self._load_error = ""
        self._loading = False
        self._allow_close = False

        self.setWindowTitle(f"{APP_DISPLAY_NAME}")
        self.resize(1400, 860)
        self.setMinimumSize(1200, 700)

        self.model = ServerTableModel(settings.is_favorite)
        self.proxy = ServerFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.set_favorite_checker(settings.is_favorite)
        self.table = ServerTable(self.model, self.proxy)
        self.details = ServerDetails(settings.is_favorite)
        self.panel = ConnectionPanel()

        self.ping = PingManager(self)
        self.vpn = VpnManager(settings, self)

        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(150)
        self._flush_timer.timeout.connect(self._flush_dirty)

        self._build_ui()
        self._connect_signals()
        self._restore_state()
        self._apply_filters()
        self._update_stats()
        self._update_buttons()
        self._refresh_placeholder()

    # =================================================================== UI
    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())
        outer.addWidget(self._build_notice())
        outer.addWidget(self._build_filter_bar())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(16, 0, 0, 12)
        left_layout.setSpacing(8)
        left_layout.addWidget(self.table, 1)
        self.stats_label = QLabel("")
        self.stats_label.setObjectName("Muted")
        self.stats_label.setTextFormat(Qt.TextFormat.PlainText)
        left_layout.addWidget(self.stats_label)
        splitter.addWidget(left)

        right_inner = QWidget()
        right_layout = QVBoxLayout(right_inner)
        right_layout.setContentsMargins(0, 0, 8, 12)
        right_layout.setSpacing(12)
        right_layout.addWidget(self.details)
        right_layout.addWidget(self.panel, 1)
        right = QScrollArea()
        right.setWidgetResizable(True)
        right.setFrameShape(QFrame.Shape.NoFrame)
        right.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right.setMinimumWidth(410)
        right.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        right.setWidget(right_inner)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([940, 450])
        outer.addWidget(splitter, 1)

        # Status bar
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        self.progress_label = QLabel("")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(220)
        self.progress.setTextVisible(False)
        self.progress_label.hide()
        self.progress.hide()
        bar.addPermanentWidget(self.progress_label)
        bar.addPermanentWidget(self.progress)

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(10)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel(APP_DISPLAY_NAME)
        title.setObjectName("Title")
        subtitle = QLabel(f"Public relay manager · v{APP_VERSION}")
        subtitle.setObjectName("Subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        layout.addLayout(titles)
        layout.addSpacing(20)

        self.refresh_btn = make_button("Refresh Servers", "primary", "Download the current relay list from VPN Gate (F5)")
        self.test_all_btn = make_button("Test All Pings", tooltip="Ping every retrieved server")
        self.test_sel_btn = make_button("Test Selected", tooltip="Ping only the selected rows")
        self.stop_btn = make_button("Stop Testing", "danger", "Cancel the running ping test or download")
        self.best_btn = make_button("Find Best Server", tooltip="Rank tested servers by a strategy of your choice")
        for button in (self.refresh_btn, self.test_all_btn, self.test_sel_btn, self.stop_btn, self.best_btn):
            layout.addWidget(button)
        layout.addStretch(1)

        self.settings_btn = make_button("Settings", "ghost")
        layout.addWidget(self.settings_btn)
        self.header_pill = StatusPill("Disconnected", "idle")
        self.header_pill.setToolTip("VPN connection status")
        layout.addWidget(self.header_pill)
        return header

    def _build_notice(self) -> QWidget:
        self.notice = QFrame()
        self.notice.setObjectName("Notice")
        layout = QHBoxLayout(self.notice)
        layout.setContentsMargins(14, 8, 8, 8)
        text = QLabel("⚠  " + PRIVACY_NOTICE)
        text.setWordWrap(True)
        text.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(text, 1)
        close = make_button("Dismiss", "ghost")
        close.clicked.connect(self.notice.hide)
        layout.addWidget(close)
        wrapper = QWidget()
        wl = QVBoxLayout(wrapper)
        wl.setContentsMargins(16, 12, 16, 0)
        wl.addWidget(self.notice)
        return wrapper

    def _build_filter_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("FilterBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search country, hostname or IP…  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(240)
        layout.addWidget(self.search, 2)

        self.country_combo = QComboBox()
        self.country_combo.setMinimumWidth(170)
        self.country_combo.addItem("All countries", "")
        layout.addWidget(self.country_combo, 1)

        self.sort_combo = QComboBox()
        self.sort_combo.setMinimumWidth(190)
        for label, _col, _order in SORT_OPTIONS:
            self.sort_combo.addItem(label)
        self.sort_combo.setToolTip("Sort order (you can also click any column header)")
        layout.addWidget(self.sort_combo, 1)

        self.min_speed = QDoubleSpinBox()
        self.min_speed.setRange(0, 1000)
        self.min_speed.setDecimals(0)
        self.min_speed.setSingleStep(5)
        self.min_speed.setSpecialValueText("Any speed")
        self.min_speed.setPrefix("≥ ")
        self.min_speed.setSuffix(" Mbps")
        self.min_speed.setToolTip("Minimum reported speed")
        layout.addWidget(self.min_speed)

        self.max_ping = QSpinBox()
        self.max_ping.setRange(0, 5000)
        self.max_ping.setSingleStep(10)
        self.max_ping.setSpecialValueText("Any ping")
        self.max_ping.setPrefix("≤ ")
        self.max_ping.setSuffix(" ms")
        self.max_ping.setToolTip("Maximum measured (actual) ping. Untested servers are hidden while this is set.")
        layout.addWidget(self.max_ping)

        self.hide_unreachable = QCheckBox("Hide unreachable")
        self.only_tested = QCheckBox("Tested only")
        self.only_favorites = QCheckBox("★ Favourites")
        for box in (self.hide_unreachable, self.only_tested, self.only_favorites):
            layout.addWidget(box)

        self.reset_btn = make_button("Reset", "ghost", "Clear all filters")
        layout.addWidget(self.reset_btn)
        return bar

    # ============================================================== signals
    def _connect_signals(self) -> None:
        self.refresh_btn.clicked.connect(lambda: self.refresh_servers(True))
        self.test_all_btn.clicked.connect(self.test_all)
        self.test_sel_btn.clicked.connect(self.test_selected)
        self.stop_btn.clicked.connect(self.stop_work)
        self.best_btn.clicked.connect(self.find_best)
        self.settings_btn.clicked.connect(self.open_settings)

        self.search.textChanged.connect(self._apply_filters)
        self.country_combo.currentIndexChanged.connect(self._apply_filters)
        self.min_speed.valueChanged.connect(self._apply_filters)
        self.max_ping.valueChanged.connect(self._apply_filters)
        for box in (self.hide_unreachable, self.only_tested, self.only_favorites):
            box.toggled.connect(self._apply_filters)
        self.sort_combo.currentIndexChanged.connect(self._apply_sort)
        self.reset_btn.clicked.connect(self.reset_filters)

        self.table.current_server_changed.connect(self._on_current_server)
        self.table.server_activated.connect(self.choose_server)
        self.table.choose_requested.connect(self.choose_server)
        self.table.favorite_toggled.connect(self.toggle_favorite)
        self.table.test_selected_requested.connect(self.test_selected)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        self.proxy.rowsInserted.connect(self._update_stats)
        self.proxy.rowsRemoved.connect(self._update_stats)
        self.proxy.layoutChanged.connect(self._update_stats)
        self.proxy.modelReset.connect(self._update_stats)

        self.details.choose_requested.connect(self.choose_server)
        self.details.favorite_toggled.connect(self.toggle_favorite)
        self.details.test_requested.connect(lambda server: self._start_ping([server]))

        self.panel.connect_requested.connect(self.connect_vpn)
        self.panel.disconnect_requested.connect(self.vpn.stop_connection)
        self.panel.restart_admin_requested.connect(self.restart_as_admin)
        self.panel.settings_requested.connect(self.open_settings)

        self.ping.result.connect(self._on_ping_result)
        self.ping.progress.connect(self._on_ping_progress)
        self.ping.batch_started.connect(self._on_ping_started)
        self.ping.batch_finished.connect(self._on_ping_finished)

        self.vpn.state_changed.connect(self._on_vpn_state)
        self.vpn.log_line.connect(self.panel.append_log)
        self.vpn.connected.connect(self._on_vpn_connected)
        self.vpn.error.connect(self._on_vpn_error)

        QShortcut(QKeySequence("F5"), self, activated=self.refresh_servers)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: (self.search.setFocus(), self.search.selectAll()))

    # ========================================================== persistence
    def _restore_state(self) -> None:
        s = self.settings
        geometry = str(s.get("geometry"))
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii", "ignore")))
        self.min_speed.setValue(float(s.get("filter_min_speed")))
        self.max_ping.setValue(int(s.get("filter_max_ping")))
        self.hide_unreachable.setChecked(bool(s.get("filter_hide_unreachable")))
        self.only_tested.setChecked(bool(s.get("filter_only_tested")))
        self.only_favorites.setChecked(bool(s.get("filter_only_favorites")))
        index = int(s.get("sort_index"))
        self.sort_combo.setCurrentIndex(index if 0 <= index < len(SORT_OPTIONS) else 0)
        self._apply_sort()

    def _save_filters(self) -> None:
        self.settings.set_many({
            "filter_country": str(self.country_combo.currentData() or ""),
            "filter_min_speed": self.min_speed.value(),
            "filter_max_ping": self.max_ping.value(),
            "filter_hide_unreachable": self.hide_unreachable.isChecked(),
            "filter_only_tested": self.only_tested.isChecked(),
            "filter_only_favorites": self.only_favorites.isChecked(),
            "sort_index": self.sort_combo.currentIndex(),
        })

    # ============================================================== helpers
    def _run_task(
        self,
        fn: Callable[[TaskContext], object],
        on_success: Optional[Callable] = None,
        on_failure: Optional[Callable] = None,
        on_progress: Optional[Callable] = None,
        on_cancelled: Optional[Callable] = None,
    ) -> TaskWorker:
        """Start a background task. Callbacks must be bound methods of QObjects (queued delivery)."""
        worker = TaskWorker(fn, self)
        if on_success:
            worker.succeeded.connect(on_success)
        if on_failure:
            worker.failed.connect(on_failure)
        if on_progress:
            worker.progress.connect(on_progress)
        if on_cancelled:
            worker.cancelled.connect(on_cancelled)
        worker.finished.connect(self._on_task_finished)
        self._tasks.add(worker)
        worker.start()
        return worker

    def _on_task_finished(self) -> None:
        worker = self.sender()
        if isinstance(worker, TaskWorker):
            self._tasks.discard(worker)
            if worker is self._fetch_task:
                self._fetch_task = None
            worker.deleteLater()
        self._update_buttons()

    def _show_progress(self, text: str, value: int = 0, maximum: int = 0) -> None:
        self.progress_label.setText(text)
        self.progress.setRange(0, maximum)
        self.progress.setValue(value)
        self.progress_label.show()
        self.progress.show()

    def _hide_progress(self) -> None:
        self.progress_label.hide()
        self.progress.hide()

    def _message(self, text: str, timeout_ms: int = 8000) -> None:
        self.statusBar().showMessage(text, timeout_ms)

    # ============================================================ refreshing
    def startup(self) -> None:
        """Called once after the window is shown."""
        self._run_task(
            lambda ctx: check_environment(str(self.settings.get("openvpn_path"))),
            on_success=self._on_env_report,
        )
        # Show the most recently loaded servers immediately (works offline too);
        # a fresh fetch then replaces them below.
        cached = load_servers()
        if cached:
            self.servers = cached
            self._by_ip = {s.ip: s for s in self.servers}
            self.model.set_servers(self.servers)
            self._rebuild_country_combo()
            self._update_stats()
        self.refresh_servers(interactive=False)

    def refresh_servers(self, interactive: bool = True) -> None:
        if self._fetch_task is not None:
            return
        self._interactive_fetch = interactive
        self._loading = True
        self._load_error = ""
        self._refresh_placeholder()
        self._show_progress("Downloading server list…")
        self._message("Contacting VPN Gate…")
        self._fetch_task = self._run_task(
            lambda ctx: fetch_servers(progress=ctx.report, cancel=ctx.is_cancelled),
            on_success=self._on_fetch_done,
            on_failure=self._on_fetch_failed,
            on_progress=self._on_fetch_progress,
            on_cancelled=self._on_fetch_cancelled,
        )
        self._update_buttons()

    def _on_fetch_progress(self, done: int, total: int) -> None:
        if total > 0:
            self._show_progress(f"Downloading server list… {format_bytes(done)}", int(done * 100 / total), 100)
        else:
            self._show_progress(f"Downloading server list… {format_bytes(done)}")

    def _on_fetch_done(self, result: FetchResult) -> None:
        self._loading = False
        self._hide_progress()
        if self.ping.is_running:
            self.ping.stop()
        self.servers = result.servers
        self._by_ip = {s.ip: s for s in self.servers}
        self.model.set_servers(self.servers)
        save_servers(self.servers)
        self._rebuild_country_combo()

        if self._chosen is not None:
            replacement = self._by_ip.get(self._chosen.ip)
            if replacement is not None:
                self._chosen = replacement
            elif not self.vpn.is_active:
                self._chosen = None
            self.panel.set_target(self._chosen)
            self.model.set_chosen_ip(self._chosen.ip if self._chosen else None)

        self.details.show_server(self.table.current_server())
        skipped = f" ({result.skipped} invalid records skipped)" if result.skipped else ""
        self._message(f"Loaded {len(self.servers)} servers from VPN Gate{skipped}.")
        self._refresh_placeholder()
        self._update_stats()
        self._update_buttons()
        if self.settings.get("auto_test_after_refresh"):
            self.test_all()

    def _on_fetch_failed(self, message: str) -> None:
        self._loading = False
        self._hide_progress()
        self._load_error = message
        self._message("Could not retrieve the server list.", 10000)
        self._refresh_placeholder()
        if self._interactive_fetch or self.servers:
            QMessageBox.warning(
                self, "Could not refresh servers",
                f"{message}\n\nYour previous server list (if any) was kept."
            )

    def _on_fetch_cancelled(self) -> None:
        self._loading = False
        self._hide_progress()
        self._message("Download cancelled.")
        self._refresh_placeholder()

    def _rebuild_country_combo(self) -> None:
        current = str(self.country_combo.currentData() or self.settings.get("filter_country") or "")
        counts: dict[str, tuple[str, int]] = {}
        for s in self.servers:
            name, n = counts.get(s.country_code, (s.country, 0))
            counts[s.country_code] = (name, n + 1)
        self.country_combo.blockSignals(True)
        self.country_combo.clear()
        self.country_combo.addItem(f"All countries ({len(self.servers)})", "")
        for code, (name, n) in sorted(counts.items(), key=lambda kv: kv[1][0].lower()):
            self.country_combo.addItem(f"{flag_emoji(code)}  {name} ({n})", code)
        index = self.country_combo.findData(current)
        self.country_combo.setCurrentIndex(index if index >= 0 else 0)
        self.country_combo.blockSignals(False)
        self._apply_filters()

    # ============================================================== filters
    def _apply_filters(self, *_args) -> None:
        self.proxy.set_filters(
            search=self.search.text().strip(),
            country=str(self.country_combo.currentData() or ""),
            min_speed=self.min_speed.value(),
            max_ping=self.max_ping.value(),
            hide_unreachable=self.hide_unreachable.isChecked(),
            only_tested=self.only_tested.isChecked(),
            only_favorites=self.only_favorites.isChecked(),
        )
        self._save_filters()
        self._refresh_placeholder()
        self._update_stats()

    def _apply_sort(self, *_args) -> None:
        _label, column, order = SORT_OPTIONS[max(0, self.sort_combo.currentIndex())]
        self.table.sortByColumn(column, order)
        self.settings.set("sort_index", self.sort_combo.currentIndex())

    def reset_filters(self) -> None:
        for widget in (self.search, self.country_combo, self.min_speed, self.max_ping,
                       self.hide_unreachable, self.only_tested, self.only_favorites):
            widget.blockSignals(True)
        self.search.clear()
        self.country_combo.setCurrentIndex(0)
        self.min_speed.setValue(0)
        self.max_ping.setValue(0)
        for box in (self.hide_unreachable, self.only_tested, self.only_favorites):
            box.setChecked(False)
        for widget in (self.search, self.country_combo, self.min_speed, self.max_ping,
                       self.hide_unreachable, self.only_tested, self.only_favorites):
            widget.blockSignals(False)
        self._apply_filters()

    def _refresh_placeholder(self) -> None:
        if self._loading:
            text = "Retrieving the public relay list from VPN Gate…"
        elif not self.servers and self._load_error:
            text = f"{self._load_error}\n\nPress “Refresh Servers” to try again."
        elif not self.servers:
            text = "No servers loaded yet.\n\nPress “Refresh Servers” to download the public relay list."
        else:
            text = "No servers match the current filters.\n\nAdjust or reset the filters to see more relays."
        self.table.set_placeholder(text)

    def _update_stats(self, *_args) -> None:
        total = len(self.servers)
        shown = self.proxy.rowCount()
        tested = sum(1 for s in self.servers if s.tested)
        reachable = sum(1 for s in self.servers if s.status == PingStatus.ONLINE)
        unreachable = sum(1 for s in self.servers if s.status in (PingStatus.TIMEOUT, PingStatus.ERROR))
        blocked = sum(1 for s in self.servers if s.status == PingStatus.BLOCKED)
        parts = [f"Servers: {total}", f"Shown: {shown}", f"Tested: {tested}", f"Reachable: {reachable}",
                 f"Unreachable: {unreachable}"]
        if blocked:
            parts.append(f"ICMP blocked: {blocked}")
        self.stats_label.setText("   ·   ".join(parts))

    # ============================================================ selection
    def _on_current_server(self, server: Optional[Server]) -> None:
        self.details.show_server(server)
        self.details.set_test_enabled(not self.ping.is_running)

    def choose_server(self, server: Server) -> None:
        if self.vpn.is_active:
            self._message("Disconnect first to choose a different server.")
            return
        self._chosen = server
        self.model.set_chosen_ip(server.ip)
        self.panel.set_target(server)
        self._message(f"Selected {server.display_name} ({server.ip}) for connection.")

    def toggle_favorite(self, server: Server) -> None:
        now_fav = self.settings.toggle_favorite(server.ip)
        self.model.refresh_servers([server.ip])
        if self.details.current() is server:
            self.details.refresh()
        self._message(f"{'Added to' if now_fav else 'Removed from'} favourites: {server.display_name}")

    # ================================================================ pings
    def test_all(self) -> None:
        if not self.servers:
            QMessageBox.information(self, "No servers", "Refresh the server list first.")
            return
        self._start_ping(list(self.servers))

    def test_selected(self) -> None:
        selected = self.table.selected_servers()
        if not selected:
            current = self.table.current_server()
            selected = [current] if current else []
        if not selected:
            QMessageBox.information(self, "No selection", "Select one or more servers in the table first.")
            return
        self._start_ping(selected)

    def _start_ping(self, servers: list[Server]) -> None:
        if self.ping.is_running:
            self._message("A ping test is already running. Stop it first.")
            return
        if not servers:
            return
        self._ping_targets = {s.ip: s for s in servers}
        jobs = []
        for s in servers:
            s.reset_test()
            s.status = PingStatus.TESTING
            jobs.append(PingJob(s.ip, s.config_info.tcp_port))
        self.model.refresh_servers(self._ping_targets.keys())
        self.details.refresh()
        self.ping.start(
            jobs,
            concurrency=int(self.settings.get("ping_concurrency")),
            timeout_ms=int(self.settings.get("ping_timeout_ms")),
            count=int(self.settings.get("ping_count")),
        )

    def _on_ping_started(self, total: int) -> None:
        self._show_progress(f"Testing pings 0/{total}", 0, total)
        self._update_buttons()

    def _on_ping_result(self, ip: str, result: PingResult) -> None:
        server = self._ping_targets.get(ip)
        if server is None:
            return
        server.apply_result(result)
        self._dirty.add(ip)
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _on_ping_progress(self, done: int, total: int) -> None:
        self._show_progress(f"Testing pings {done}/{total}", done, total)

    def _flush_dirty(self) -> None:
        if not self._dirty:
            return
        dirty, self._dirty = self._dirty, set()
        self.model.refresh_servers(dirty)
        current = self.details.current()
        if current is not None and current.ip in dirty:
            self.details.refresh()
        if self._chosen is not None and self._chosen.ip in dirty:
            self.panel.refresh_target()
        self._update_stats()

    def _on_ping_finished(self, cancelled: bool) -> None:
        self._flush_dirty()
        stale = [s.ip for s in self._ping_targets.values() if s.status == PingStatus.TESTING]
        for ip in stale:
            self._ping_targets[ip].reset_test()
        self.model.refresh_servers(stale)
        self.details.refresh()
        self._hide_progress()
        self._update_stats()
        self._update_buttons()
        tested = sum(1 for s in self._ping_targets.values() if s.tested)
        reachable = sum(1 for s in self._ping_targets.values() if s.status == PingStatus.ONLINE)
        if cancelled:
            self._message(f"Ping test stopped. {tested} servers tested, {reachable} reachable.")
        else:
            self._message(f"Ping test finished. {tested} servers tested, {reachable} reachable.", 12000)

    def stop_work(self) -> None:
        if self.ping.is_running:
            self.ping.stop()
            self._message("Stopping ping test…")
        if self._fetch_task is not None:
            self._fetch_task.cancel()

    # ============================================================ best server
    def find_best(self) -> None:
        dialog = BestServerDialog(self.servers, str(self.settings.get("best_strategy")), self)
        accepted = dialog.exec()
        self.settings.set("best_strategy", dialog.strategy)
        server = dialog.selected_server
        if accepted and server is not None:
            self.choose_server(server)
            self.table.select_server(server)

    # ================================================================== VPN
    def _ensure_notice_accepted(self) -> bool:
        if self.settings.get("notice_accepted"):
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Before you connect")
        box.setText(PRIVACY_NOTICE)
        box.setInformativeText("VPN Gate Manager does not store credentials and does not control what relay operators do.")
        remember = QCheckBox("Don't show this again")
        box.setCheckBox(remember)
        box.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        box.button(QMessageBox.StandardButton.Ok).setText("I understand, connect")
        if box.exec() != QMessageBox.StandardButton.Ok:
            return False
        if remember.isChecked():
            self.settings.set("notice_accepted", True)
        return True

    def connect_vpn(self) -> None:
        server = self._chosen
        if server is None:
            QMessageBox.information(self, "No server", "Double-click a server in the table to select it first.")
            return
        if self.vpn.is_active:
            return
        if not self._ensure_notice_accepted():
            return
        self.vpn.start_connection(server)

    def _on_vpn_state(self, state: VpnState, message: str) -> None:
        self.panel.set_state(state, message)
        pill = {
            VpnState.DISCONNECTED: ("idle", "Disconnected"),
            VpnState.CONNECTING: ("busy", "Connecting…"),
            VpnState.CONNECTED: ("ok", "Connected"),
            VpnState.DISCONNECTING: ("busy", "Disconnecting…"),
        }[state]
        text = pill[1]
        server = self.vpn.server
        if state == VpnState.CONNECTED and server is not None:
            text = f"Connected · {server.country}"
        self.header_pill.set_state(pill[0], text)
        if state == VpnState.CONNECTING and server is not None:
            self.model.set_connected_ip(server.ip)
        elif state == VpnState.DISCONNECTED:
            self.model.set_connected_ip(None)

    def _on_vpn_connected(self) -> None:
        self.panel.set_public_ip("checking…")
        QTimer.singleShot(1500, self._lookup_public_ip)

    def _lookup_public_ip(self) -> None:
        if self.vpn.state != VpnState.CONNECTED:
            return
        self._run_task(
            lambda ctx: fetch_public_ip(cancel=ctx.is_cancelled),
            on_success=self._on_public_ip,
            on_failure=self._on_public_ip_failed,
        )

    def _on_public_ip(self, ip: str) -> None:
        if self.vpn.state == VpnState.CONNECTED:
            self.panel.set_public_ip(ip)

    def _on_public_ip_failed(self, message: str) -> None:
        if self.vpn.state == VpnState.CONNECTED:
            self.panel.set_public_ip("unavailable")
            self.panel.append_log(message)

    def _on_vpn_error(self, code: str, message: str) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("VPN connection")
        box.setText(message)
        admin_btn = settings_btn = None
        if code == "admin_required" and IS_WINDOWS:
            admin_btn = box.addButton("Restart as Administrator", QMessageBox.ButtonRole.AcceptRole)
        if code in ("openvpn_missing", "adapter"):
            settings_btn = box.addButton("Open Settings", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if admin_btn is not None and clicked is admin_btn:
            self.restart_as_admin()
        elif settings_btn is not None and clicked is settings_btn:
            self.open_settings()

    # ============================================================ environment
    def _on_env_report(self, report: EnvironmentReport) -> None:
        if report.ready:
            self.panel.set_environment_warning("", False, False)
            return
        text = "Connecting is not possible yet:\n• " + "\n• ".join(report.problems)
        needs_admin = not report.admin
        self.panel.set_environment_warning(
            text,
            offer_admin=needs_admin and IS_WINDOWS,
            offer_settings=report.exe_path is None or any("TAP" in p for p in report.problems),
        )

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            self._message("Settings saved.")
            self._run_task(
                lambda ctx: check_environment(str(self.settings.get("openvpn_path"))),
                on_success=self._on_env_report,
            )
            self._update_buttons()

    def restart_as_admin(self) -> None:
        if not IS_WINDOWS:
            QMessageBox.information(self, "Administrator required",
                                    "Start this application with sudo / as root to allow OpenVPN to configure the network.")
            return
        if self.vpn.is_active:
            QMessageBox.information(self, "Connection active", "Disconnect before restarting with elevated rights.")
            return
        if relaunch_as_admin():
            self._allow_close = True
            QApplication.quit()
        else:
            QMessageBox.warning(self, "Elevation cancelled",
                                "Administrator access was not granted. Right-click the application and choose "
                                "“Run as administrator” instead.")

    # ================================================================ buttons
    def _update_buttons(self) -> None:
        pinging = self.ping.is_running
        fetching = self._fetch_task is not None
        have = bool(self.servers)
        self.refresh_btn.setEnabled(not fetching)
        self.test_all_btn.setEnabled(have and not pinging and not fetching)
        self.test_sel_btn.setEnabled(have and not pinging and bool(self.table.selected_servers()))
        self.stop_btn.setEnabled(pinging or fetching)
        self.best_btn.setEnabled(have)
        self.details.set_test_enabled(not pinging)

    # ================================================================== exit
    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self.vpn.is_active and not self._allow_close:
            answer = QMessageBox.question(
                self, "VPN connection active",
                "A VPN connection is active. Disconnect and exit?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.settings.set("geometry", bytes(self.saveGeometry().toBase64()).decode("ascii"))
        self.ping.shutdown()
        self.vpn.shutdown()
        for worker in list(self._tasks):
            worker.cancel()
            if not worker.wait(2500):
                log.warning("Background task did not stop; terminating it at exit")
                worker.terminate()
                worker.wait(500)
        event.accept()
