"""Settings dialog: OpenVPN path, timeouts, ping options and an environment check."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget)

from config.constants import OPENVPN_DOWNLOAD_URL
from core.tasks import TaskWorker
from core.vpn_manager import EnvironmentReport, check_environment, find_openvpn
from gui.widgets import make_button
from utils.settings import Settings
from utils.system import IS_WINDOWS


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._worker: Optional[TaskWorker] = None
        self.setWindowTitle("Settings")
        self.setMinimumWidth(620)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # ---- OpenVPN
        vpn_box = QGroupBox("OpenVPN")
        vpn_form = QFormLayout(vpn_box)
        vpn_form.setVerticalSpacing(10)
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(str(settings.get("openvpn_path")))
        self.path_edit.setPlaceholderText("Leave empty to auto-detect (e.g. C:\\Program Files\\OpenVPN\\bin\\openvpn.exe)")
        browse = make_button("Browse…")
        detect = make_button("Auto-detect")
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)
        path_row.addWidget(detect)
        vpn_form.addRow("Executable", path_row)

        self.connect_timeout = QSpinBox()
        self.connect_timeout.setRange(10, 300)
        self.connect_timeout.setSuffix(" s")
        self.connect_timeout.setValue(int(settings.get("connect_timeout_s")))
        vpn_form.addRow("Connection timeout", self.connect_timeout)

        self.route_all = QCheckBox("Route all traffic through the VPN (redirect-gateway def1)")
        self.route_all.setChecked(bool(settings.get("route_all_traffic")))
        vpn_form.addRow("", self.route_all)
        layout.addWidget(vpn_box)

        # ---- Ping
        ping_box = QGroupBox("Ping testing")
        ping_form = QFormLayout(ping_box)
        ping_form.setVerticalSpacing(10)
        self.ping_timeout = QSpinBox()
        self.ping_timeout.setRange(500, 10_000)
        self.ping_timeout.setSingleStep(250)
        self.ping_timeout.setSuffix(" ms")
        self.ping_timeout.setValue(int(settings.get("ping_timeout_ms")))
        self.ping_count = QSpinBox()
        self.ping_count.setRange(1, 5)
        self.ping_count.setValue(int(settings.get("ping_count")))
        self.concurrency = QSpinBox()
        self.concurrency.setRange(1, 64)
        self.concurrency.setValue(int(settings.get("ping_concurrency")))
        self.auto_test = QCheckBox("Test all pings automatically after refreshing the server list")
        self.auto_test.setChecked(bool(settings.get("auto_test_after_refresh")))
        ping_form.addRow("Timeout per reply", self.ping_timeout)
        ping_form.addRow("Pings per server", self.ping_count)
        ping_form.addRow("Concurrent probes", self.concurrency)
        ping_form.addRow("", self.auto_test)
        layout.addWidget(ping_box)

        # ---- Environment check
        env_box = QGroupBox("Environment check")
        env_layout = QVBoxLayout(env_box)
        env_row = QHBoxLayout()
        self.check_btn = make_button("Check OpenVPN, privileges and adapters")
        env_row.addWidget(self.check_btn)
        env_row.addStretch(1)
        env_layout.addLayout(env_row)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setFixedHeight(140)
        self.report.setPlaceholderText(f"Press the button to verify your setup. Download OpenVPN: {OPENVPN_DOWNLOAD_URL}")
        env_layout.addWidget(self.report)
        layout.addWidget(env_box)

        note = QLabel("Settings are stored locally as JSON. No credentials are saved.")
        note.setObjectName("Muted")
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        browse.clicked.connect(self._browse)
        detect.clicked.connect(self._detect)
        self.check_btn.clicked.connect(self._run_check)

    # ------------------------------------------------------------- handlers
    def _browse(self) -> None:
        flt = "OpenVPN (openvpn.exe);;All files (*)" if IS_WINDOWS else "All files (*)"
        path, _ = QFileDialog.getOpenFileName(self, "Select the OpenVPN executable", self.path_edit.text(), flt)
        if path:
            self.path_edit.setText(path)

    def _detect(self) -> None:
        found = find_openvpn("")
        if found:
            self.path_edit.setText(found)
        else:
            self.report.setPlainText("OpenVPN was not found in standard locations. Install it, or use Browse… to select openvpn.exe.")

    def _run_check(self) -> None:
        if self._worker is not None:
            return
        path = self.path_edit.text().strip()
        self.check_btn.setEnabled(False)
        self.report.setPlainText("Checking…")
        worker = TaskWorker(lambda ctx: check_environment(path), self)
        worker.succeeded.connect(self._on_report)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()

    def _on_report(self, report: EnvironmentReport) -> None:
        self.report.setPlainText(report.as_text())

    def _on_failed(self, message: str) -> None:
        self.report.setPlainText(f"The check failed: {message}")

    def _on_worker_finished(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.deleteLater()
        self.check_btn.setEnabled(True)

    def done(self, result: int) -> None:  # noqa: D401 - Qt override
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(10_000)
        super().done(result)

    def accept(self) -> None:
        self._settings.set_many({
            "openvpn_path": self.path_edit.text().strip(),
            "connect_timeout_s": self.connect_timeout.value(),
            "route_all_traffic": self.route_all.isChecked(),
            "ping_timeout_ms": self.ping_timeout.value(),
            "ping_count": self.ping_count.value(),
            "ping_concurrency": self.concurrency.value(),
            "auto_test_after_refresh": self.auto_test.isChecked(),
        })
        super().accept()
