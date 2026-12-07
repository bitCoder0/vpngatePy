"""OpenVPN integration: environment detection, process lifecycle and log analysis.

Safety notes
------------
* OpenVPN is started with an argument *list* (never ``shell=True``).
* The configuration passed to OpenVPN is rebuilt by ``sanitize_config`` from an
  allow-list; downloaded files are never executed or passed through verbatim.
* Log lines are redacted before they reach the GUI or the log file.
* Success is only declared when OpenVPN prints "Initialization Sequence
  Completed" - never merely because the process started.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from config.constants import OPENVPN_DOWNLOAD_URL
from core.ovpn_config import ConfigError, sanitize_config
from core.server_model import Server
from utils.logger import get_logger
from utils.settings import Settings
from utils.system import IS_WINDOWS, is_admin, no_window_flags

log = get_logger("vpn")


class VpnState(str, Enum):
    DISCONNECTED = "Disconnected"
    CONNECTING = "Connecting"
    CONNECTED = "Connected"
    DISCONNECTING = "Disconnecting"


# ------------------------------------------------------------------ discovery
def find_openvpn(configured: str = "") -> Optional[str]:
    """Locate openvpn(.exe). A user-configured path always wins (no fallback)."""
    if configured:
        return os.path.abspath(configured) if os.path.isfile(configured) else None

    candidates: list[str] = []
    found = shutil.which("openvpn")
    if found:
        candidates.append(found)
    if IS_WINDOWS:
        for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
            base = os.environ.get(env)
            if base:
                candidates.append(str(Path(base) / "OpenVPN" / "bin" / "openvpn.exe"))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(str(Path(local) / "Programs" / "OpenVPN" / "bin" / "openvpn.exe"))
    else:
        candidates += ["/usr/sbin/openvpn", "/usr/bin/openvpn", "/usr/local/sbin/openvpn", "/opt/homebrew/sbin/openvpn"]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return None


_VERSION_CACHE: dict[str, tuple[int, ...]] = {}
_VERSION_RE = re.compile(r"OpenVPN\s+(\d+)\.(\d+)(?:\.(\d+))?", re.IGNORECASE)


def _run_quiet(args: list[str], timeout: float = 8.0) -> str:
    proc = subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        creationflags=no_window_flags(),
        check=False,
    )
    return (proc.stdout or "") + "\n" + (proc.stderr or "")


def get_openvpn_version(exe: str) -> Optional[tuple[int, ...]]:
    """Return e.g. (2, 6, 8). Note: ``openvpn --version`` exits with code 1; that is normal."""
    if exe in _VERSION_CACHE:
        return _VERSION_CACHE[exe]
    try:
        output = _run_quiet([exe, "--version"], timeout=6)
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION_RE.search(output)
    if not match:
        return None
    version = tuple(int(g) for g in match.groups(default="0"))
    _VERSION_CACHE[exe] = version
    return version


def list_tap_adapters(exe: str) -> list[str]:
    """Windows only: names of installed TAP-Windows adapters (``--show-adapters``)."""
    if not IS_WINDOWS:
        return []
    try:
        output = _run_quiet([exe, "--show-adapters"], timeout=8)
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip().split("'")[1] for line in output.splitlines() if line.strip().startswith("'") and line.count("'") >= 2]


@dataclass
class EnvironmentReport:
    exe_path: Optional[str] = None
    version: Optional[str] = None
    admin: bool = False
    adapters: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # block connecting
    notes: list[str] = field(default_factory=list)  # informational

    @property
    def ready(self) -> bool:
        return not self.problems

    def as_text(self) -> str:
        lines = [
            f"OpenVPN executable : {self.exe_path or 'not found'}",
            f"OpenVPN version    : {self.version or 'unknown'}",
            f"Administrator      : {'yes' if self.admin else 'no'}",
        ]
        if IS_WINDOWS:
            lines.append(f"TAP adapters       : {', '.join(self.adapters) if self.adapters else 'none detected'}")
        if self.problems:
            lines += ["", "Problems:"] + [f"  - {p}" for p in self.problems]
        if self.notes:
            lines += ["", "Notes:"] + [f"  - {n}" for n in self.notes]
        if self.ready:
            lines += ["", "Everything required to connect was detected."]
        return "\n".join(lines)


def check_environment(configured_path: str = "") -> EnvironmentReport:
    """Inspect OpenVPN, privileges and network adapters. Safe to call from a worker thread."""
    report = EnvironmentReport(admin=is_admin())
    exe = find_openvpn(configured_path)

    if configured_path and not exe:
        report.problems.append(f"The configured OpenVPN path does not exist: {configured_path}")
    elif not exe:
        report.problems.append(
            "OpenVPN Community Edition was not found. Install it from "
            f"{OPENVPN_DOWNLOAD_URL} (or set its path in Settings)."
        )
    else:
        report.exe_path = exe
        version = get_openvpn_version(exe)
        if version:
            report.version = ".".join(str(v) for v in version)
        else:
            report.problems.append("The selected file did not identify itself as OpenVPN.")
        if IS_WINDOWS and version:
            report.adapters = list_tap_adapters(exe)
            if version >= (2, 6):
                report.notes.append(
                    "OpenVPN 2.6+ creates a Wintun/DCO adapter automatically when run as administrator; "
                    "no manual TAP adapter is required."
                )
            elif not report.adapters:
                report.problems.append(
                    "No TAP-Windows adapter is installed. Re-run the OpenVPN installer and tick "
                    "'TAP Virtual Ethernet Adapter' (or upgrade to OpenVPN 2.6+, which uses Wintun)."
                )

    if not report.admin:
        what = "Administrator" if IS_WINDOWS else "root"
        report.problems.append(
            f"{what} privileges are required: OpenVPN must create a virtual network adapter and "
            "change the routing table."
        )
    return report


# ---------------------------------------------------------------- log handling
_REDACTIONS = [
    (re.compile(r"-----BEGIN [A-Z ]+-----.*", re.DOTALL), "[redacted key material]"),
    (re.compile(r"(?i)\b(password|passwd|secret|token)\b(\s*[:=]\s*|\s+)\S+"), r"\1 [redacted]"),
    (re.compile(r"(?i)auth-token(?:-user)?\s+[^,'\"\s]+"), "auth-token [redacted]"),
    (re.compile(r"(?i)\b(?:[A-Z]:)?[\\/][^\s'\"]*vpngate_[^\s'\"]*"), "<config>"),
]


def redact(line: str) -> str:
    for pattern, replacement in _REDACTIONS:
        line = pattern.sub(replacement, line)
    return line[:600]


@dataclass(frozen=True)
class FailurePattern:
    regex: re.Pattern
    code: str
    message: str
    fatal: bool


def _p(pattern: str, code: str, message: str, fatal: bool = True) -> FailurePattern:
    return FailurePattern(re.compile(pattern, re.IGNORECASE), code, message, fatal)


FAILURE_PATTERNS = [
    _p(r"AUTH_FAILED|auth-failure", "auth",
       "The relay rejected the connection (authentication failed). The volunteer server may require "
       "credentials or has changed its policy. Try another server."),
    _p(r"There are no TAP-Windows adapters|All TAP-Windows adapters on this system are currently in use"
       r"|Cannot open TUN/TAP dev|Failed to open wintun|wintun.*(error|fail)|tap-windows6? .*not found"
       r"|Could not (create|open).*(adapter|tun)",
       "adapter",
       "OpenVPN could not open a virtual network adapter. Install the OpenVPN TAP/Wintun driver "
       "(re-run the OpenVPN installer), disable other VPN clients that hold the adapter, and run this "
       "application as Administrator."),
    _p(r"Access is denied|CreateFile failed on TAP device|elevation|must be (admin|root)|Operation not permitted",
       "admin",
       "Windows denied access to the network adapter or routing table. Restart this application as "
       "Administrator."),
    _p(r"Options error|Unrecognized option|Unknown option|invalid .* in \[CONFIG", "config",
       "OpenVPN rejected the (sanitised) configuration of this relay. Try another server."),
    _p(r"Initialization Sequence Completed With Errors|route addition failed|ROUTE: route addition failed"
       r"|netsh.* failed",
       "routes",
       "The tunnel started but OpenVPN could not set up routes/DNS. This usually means missing "
       "administrator rights.", False),
    _p(r"Cipher.*(not supported|negotiation failed)|no common cipher|Unsupported cipher|Cannot find cipher"
       r"|cipher .* not allowed",
       "cipher",
       "OpenVPN could not agree on an encryption cipher with this relay. This usually means the relay "
       "runs an older OpenVPN version that only supports a legacy cipher. Try another server, and make "
       "sure you are using OpenVPN 2.5 or newer."),
    _p(r"Cannot resolve host address|RESOLVE:", "resolve",
       "The relay's host name could not be resolved. Check your DNS/internet connection.", False),
    _p(r"TLS Error: TLS key negotiation failed|TLS handshake failed|TLS Error: TLS handshake failed", "tls",
       "TLS handshake failed: the relay is unreachable, offline, or blocked by your network/firewall.", False),
    _p(r"Connection refused|Connection reset|Network is unreachable|No route to host", "network",
       "The relay refused or dropped the connection.", False),
]


# ------------------------------------------------------------------- process
class OpenVpnProcess(QThread):
    """Runs OpenVPN and streams its output; never blocks the GUI thread."""

    line = Signal(str)
    exited = Signal(int, str)  # exit code, spawn error ("" when OpenVPN did start)

    def __init__(self, args: list[str], cwd: str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._args = args
        self._cwd = cwd
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._stop_requested = False

    def run(self) -> None:  # noqa: D401 - Qt override
        try:
            with self._lock:
                if self._stop_requested:
                    self.exited.emit(0, "")
                    return
                self._proc = subprocess.Popen(  # noqa: S603 - fixed argument list, no shell
                    self._args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    cwd=self._cwd,
                    shell=False,
                    creationflags=no_window_flags(),
                )
        except (OSError, ValueError) as exc:
            self.exited.emit(-1, f"Could not start OpenVPN: {exc}")
            return

        proc = self._proc
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                text = raw.rstrip("\r\n")
                if text:
                    self.line.emit(text)
        except Exception:  # noqa: BLE001
            log.exception("Error while reading OpenVPN output")
        try:
            code = proc.wait()
        except Exception:  # noqa: BLE001
            code = -1
        self.exited.emit(code, "")

    def request_stop(self) -> None:
        """Ask OpenVPN to exit (SIGTERM on POSIX, TerminateProcess on Windows)."""
        with self._lock:
            self._stop_requested = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def kill(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


# -------------------------------------------------------------------- manager
class VpnManager(QObject):
    """Single-connection OpenVPN controller used by the GUI."""

    state_changed = Signal(object, str)  # VpnState, message
    log_line = Signal(str)
    connected = Signal()
    disconnected = Signal()
    error = Signal(str, str)  # code, message

    def __init__(self, settings: Settings, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._state = VpnState.DISCONNECTED
        self._proc: Optional[OpenVpnProcess] = None
        self._tmpdir: Optional[str] = None
        self._server: Optional[Server] = None
        self._stop_requested = False
        self._pending_error: Optional[tuple[str, str]] = None
        self._fatal: Optional[FailurePattern] = None
        self._hint: Optional[FailurePattern] = None

        self._timeout_timer = QTimer(self)
        self._timeout_timer.setSingleShot(True)
        self._timeout_timer.timeout.connect(self._on_connect_timeout)
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self._force_kill)

    # ------------------------------------------------------------ properties
    @property
    def state(self) -> VpnState:
        return self._state

    @property
    def is_active(self) -> bool:
        return self._state != VpnState.DISCONNECTED

    @property
    def server(self) -> Optional[Server]:
        return self._server

    # ------------------------------------------------------------ public API
    def start_connection(self, server: Server) -> bool:
        """Begin connecting. Returns False (and emits ``error``) if prerequisites fail."""
        if self._state != VpnState.DISCONNECTED:
            self.error.emit("busy", "A VPN connection is already active or in progress. Disconnect first.")
            return False
        if not server.has_config:
            self.error.emit("config", "This server has no OpenVPN configuration.")
            return False

        exe = find_openvpn(str(self._settings.get("openvpn_path")))
        if not exe:
            configured = str(self._settings.get("openvpn_path"))
            detail = (
                f"The configured path does not exist:\n{configured}\n\nFix it in Settings."
                if configured
                else "OpenVPN Community Edition is not installed (or not in a standard location).\n\n"
                f"Install it from {OPENVPN_DOWNLOAD_URL} and, if needed, set the path to openvpn.exe in Settings."
            )
            self.error.emit("openvpn_missing", detail)
            return False
        if not is_admin():
            self.error.emit(
                "admin_required",
                "OpenVPN needs administrator privileges to create the virtual network adapter and "
                "change the routing table.\n\nRestart this application as Administrator and try again.",
            )
            return False

        version = get_openvpn_version(exe)
        if version is None:
            self.error.emit("openvpn_missing", "The selected file does not appear to be a working OpenVPN executable.")
            return False

        try:
            sanitized = sanitize_config(
                server.config,
                route_all_traffic=bool(self._settings.get("route_all_traffic")),
                supports_data_ciphers=version >= (2, 5),
                supports_tls_cert_profile=version >= (2, 6),
                force_tcp=True,  # VPN Gate relays are always reached over TCP.
            )
        except ConfigError as exc:
            self.error.emit("config", f"This server's configuration was rejected: {exc}")
            return False

        try:
            self._tmpdir = tempfile.mkdtemp(prefix="vpngate_")
            cfg_path = os.path.join(self._tmpdir, "client.ovpn")
            fd = os.open(cfg_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(sanitized.text)
        except OSError as exc:
            self._cleanup_temp()
            self.error.emit("config", f"Could not write the temporary configuration file: {exc}")
            return False

        self._server = server
        self._stop_requested = False
        self._pending_error = None
        self._fatal = None
        self._hint = None

        ver_text = ".".join(str(v) for v in version)
        self._emit_log(f"Using OpenVPN {ver_text}")
        if sanitized.removed:
            names = ", ".join(sorted(set(sanitized.removed)))
            self._emit_log(f"Security: removed {len(sanitized.removed)} non-allow-listed directive(s): {names}")
        self._emit_log(f"Connecting to {server.display_name} ({server.ip}) via {sanitized.info.summary} ...")

        args = [exe, "--config", cfg_path]
        self._proc = OpenVpnProcess(args, self._tmpdir, self)
        self._proc.line.connect(self._on_line)
        self._proc.exited.connect(self._on_exited)
        self._set_state(VpnState.CONNECTING, f"Connecting to {server.ip} ...")
        timeout_s = max(10, int(self._settings.get("connect_timeout_s")))
        self._timeout_timer.start(timeout_s * 1000)
        self._proc.start()
        return True

    def stop_connection(self) -> None:
        """Disconnect (or cancel a connection attempt). Non-blocking."""
        if self._state in (VpnState.DISCONNECTED, VpnState.DISCONNECTING) or self._proc is None:
            return
        self._stop_requested = True
        self._timeout_timer.stop()
        self._set_state(VpnState.DISCONNECTING, "Disconnecting ...")
        self._emit_log("Stopping OpenVPN ...")
        self._proc.request_stop()
        self._kill_timer.start(7000)

    def shutdown(self) -> None:
        """Blocking teardown for application exit."""
        self._timeout_timer.stop()
        self._kill_timer.stop()
        proc = self._proc
        if proc is not None:
            self._stop_requested = True
            proc.request_stop()
            if not proc.wait(6000):
                proc.kill()
                proc.wait(3000)
        self._cleanup_temp()

    # ------------------------------------------------------------- internals
    def _emit_log(self, text: str) -> None:
        text = redact(text)
        log.info("openvpn: %s", text)
        self.log_line.emit(text)

    def _set_state(self, state: VpnState, message: str = "") -> None:
        self._state = state
        self.state_changed.emit(state, message)

    def _cleanup_temp(self) -> None:
        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None

    def _on_line(self, raw: str) -> None:
        text = redact(raw)
        log.info("openvpn: %s", text)
        self.log_line.emit(text)
        if self._state == VpnState.DISCONNECTING:
            return

        lowered = raw.lower()
        if "initialization sequence completed" in lowered and "with errors" not in lowered:
            if self._state == VpnState.CONNECTING:
                self._timeout_timer.stop()
                self._set_state(VpnState.CONNECTED, "Connected")
                self.connected.emit()
            return

        for pattern in FAILURE_PATTERNS:
            if pattern.regex.search(raw):
                if pattern.fatal:
                    if self._fatal is None:
                        self._fatal = pattern
                else:
                    self._hint = pattern
                if pattern.code in ("routes",) and self._state == VpnState.CONNECTING:
                    # Tunnel is unusable without routes: fail fast instead of pretending success.
                    self._pending_error = (pattern.code, pattern.message)
                    self.stop_connection()
                break

    def _on_connect_timeout(self) -> None:
        if self._state != VpnState.CONNECTING:
            return
        reason = self._fatal or self._hint
        message = "The connection attempt timed out."
        if reason:
            message += f"\n\nMost likely cause: {reason.message}"
        else:
            message += "\n\nThe relay did not complete the handshake. It may be offline or blocked; try another server."
        self._pending_error = ("timeout", message)
        self._emit_log("Connection timed out.")
        self.stop_connection()

    def _force_kill(self) -> None:
        if self._proc is not None and self._proc.isRunning():
            self._emit_log("OpenVPN did not exit gracefully; killing the process.")
            self._proc.kill()

    def _on_exited(self, code: int, spawn_error: str) -> None:
        self._timeout_timer.stop()
        self._kill_timer.stop()
        was_connected = self._state == VpnState.CONNECTED
        proc = self._proc
        self._proc = None
        if proc is not None:
            proc.wait(2000)
            proc.deleteLater()
        self._cleanup_temp()

        failure: Optional[tuple[str, str]] = None
        if spawn_error:
            failure = ("process", spawn_error)
        elif self._pending_error:
            failure = self._pending_error
        elif not self._stop_requested:
            reason = self._fatal or self._hint
            if was_connected:
                failure = ("terminated", f"OpenVPN terminated unexpectedly (exit code {code}). The VPN connection was lost.")
                if reason:
                    failure = ("terminated", failure[1] + f"\n\n{reason.message}")
            elif reason:
                failure = (reason.code, reason.message)
            else:
                failure = ("process", f"OpenVPN exited with code {code} before the tunnel was established. See the log for details.")

        self._emit_log(f"OpenVPN stopped (exit code {code}).")
        self._server = None
        self._pending_error = None
        self._stop_requested = False
        self._set_state(VpnState.DISCONNECTED, "Disconnected")
        self.disconnected.emit()
        if failure:
            self.error.emit(failure[0], failure[1])
