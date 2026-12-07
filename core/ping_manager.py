"""Real, asynchronous latency testing.

* Uses the operating system's ``ping`` command (ICMP). On Windows that is
  ``ping -n <count> -w <timeout_ms> <ip>``.
* Runs in a QThread that drives a bounded ThreadPoolExecutor, so the GUI never
  blocks and the number of simultaneous probes is limited.
* If ICMP gets no answer but the relay's config advertises a TCP port that
  accepts a connection, the server is reported as "ICMP blocked" rather than
  offline. A bare timeout is reported as *Timeout* (not proof of being down).
* Only validated, public IP addresses are ever passed to ``ping``.
"""
from __future__ import annotations

import ipaddress
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from core.server_model import PingResult, PingStatus
from utils.logger import get_logger
from utils.system import no_window_flags

log = get_logger("ping")

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# "time=12ms", "time<1ms", "Zeit=12ms", "time=12.3 ms" ...
_REPLY_TIME = re.compile(r"[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", re.IGNORECASE)


@dataclass(frozen=True)
class PingJob:
    ip: str
    tcp_port: Optional[int] = None  # TCP port from the relay config (fallback probe)


# ------------------------------------------------------------------ ICMP ping
def _ping_executable() -> Optional[str]:
    if IS_WINDOWS:
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "PING.EXE"
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ping")


def build_ping_command(executable: str, ip: str, count: int, timeout_ms: int) -> list[str]:
    """Build the argument list for the platform's ping command (no shell involved)."""
    address = str(ipaddress.ip_address(ip))  # raises ValueError for anything else
    if IS_WINDOWS:
        return [executable, "-n", str(count), "-w", str(timeout_ms), address]
    if IS_MAC:
        return [executable, "-n", "-c", str(count), "-W", str(timeout_ms), address]
    return [executable, "-n", "-c", str(count), "-W", str(max(1, math.ceil(timeout_ms / 1000))), address]


def parse_ping_output(output: str) -> list[float]:
    """Extract per-reply round-trip times (ms) from ping output.

    Only reply lines (which always contain "TTL") are considered, so the
    Windows summary line ("Minimum = 12ms ...") is ignored. Windows prints
    "time<1ms" for sub-millisecond replies; that is recorded as 1 ms.
    """
    times: list[float] = []
    for line in output.splitlines():
        if "ttl" not in line.lower():
            continue
        match = _REPLY_TIME.search(line)
        if not match:
            continue
        value = float(match.group(1).replace(",", "."))
        if match.group(0).startswith("<"):
            value = max(value, 1.0)
        times.append(value)
    return times


def icmp_ping(ip: str, count: int, timeout_ms: int) -> PingResult:
    executable = _ping_executable()
    if not executable:
        return PingResult(PingStatus.ERROR, None, "The system 'ping' command was not found.")
    try:
        command = build_ping_command(executable, ip, count, timeout_ms)
    except ValueError:
        return PingResult(PingStatus.ERROR, None, "Invalid IP address.")

    guard = count * (timeout_ms / 1000 + 1) + 3
    try:
        proc = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=guard,
            creationflags=no_window_flags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return PingResult(PingStatus.TIMEOUT, None, f"No ICMP reply within {timeout_ms} ms.")
    except OSError as exc:
        return PingResult(PingStatus.ERROR, None, f"Could not run ping: {exc}")

    times = parse_ping_output(proc.stdout or "")
    if times:
        average = round(sum(times) / len(times), 1)
        return PingResult(PingStatus.ONLINE, average, f"{len(times)} of {count} replies")

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()
    if any(k in combined for k in ("could not find host", "unknown host", "name or service not known", "bad address")):
        return PingResult(PingStatus.ERROR, None, "The address could not be resolved.")
    if any(k in combined for k in ("general failure", "transmit failed", "network is unreachable", "no route to host")):
        return PingResult(PingStatus.ERROR, None, "Your computer has no route to this address (network problem).")
    return PingResult(PingStatus.TIMEOUT, None, f"No ICMP reply within {timeout_ms} ms.")


def tcp_probe(ip: str, port: int, timeout_s: float) -> Optional[float]:
    """Measure a TCP connect time; None if the connection fails."""
    started = time.perf_counter()
    try:
        with socket.create_connection((ip, port), timeout=timeout_s):
            return (time.perf_counter() - started) * 1000
    except OSError:
        return None


def probe(job: PingJob, count: int, timeout_ms: int, cancel: threading.Event) -> PingResult:
    result = icmp_ping(job.ip, count, timeout_ms)
    if result.status == PingStatus.TIMEOUT:
        if job.tcp_port and not cancel.is_set():
            tcp_ms = tcp_probe(job.ip, job.tcp_port, timeout_ms / 1000)
            if tcp_ms is not None:
                return PingResult(
                    PingStatus.BLOCKED,
                    None,
                    f"No ICMP reply, but TCP port {job.tcp_port} accepted a connection "
                    f"in {tcp_ms:.0f} ms. ICMP is probably blocked; the relay may still work.",
                    tcp_ms=tcp_ms,
                )
        result.detail = (
            f"No ICMP reply within {timeout_ms} ms. The relay may block ping, be offline, "
            "or be unreachable from your network - this does not prove it is down."
        )
    return result


# --------------------------------------------------------------------- worker
class PingWorker(QThread):
    """Probes a batch of jobs with bounded concurrency."""

    result = Signal(str, object)  # ip, PingResult
    progress = Signal(int, int)  # done, total

    def __init__(self, jobs: list[PingJob], concurrency: int, timeout_ms: int, count: int, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._jobs = jobs
        self._concurrency = max(1, min(64, concurrency))
        self._timeout_ms = max(200, min(15_000, timeout_ms))
        self._count = max(1, min(10, count))
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def was_cancelled(self) -> bool:
        return self._cancel.is_set()

    def _run_job(self, job: PingJob) -> Optional[tuple[str, PingResult]]:
        if self._cancel.is_set():
            return None
        try:
            outcome = probe(job, self._count, self._timeout_ms, self._cancel)
        except Exception as exc:  # noqa: BLE001 - never let one probe kill the batch
            log.exception("Probe crashed for %s", job.ip)
            outcome = PingResult(PingStatus.ERROR, None, f"Unexpected error: {exc}")
        if self._cancel.is_set():
            return None
        return job.ip, outcome

    def run(self) -> None:  # noqa: D401 - Qt override
        total = len(self._jobs)
        done = 0
        try:
            with ThreadPoolExecutor(max_workers=self._concurrency, thread_name_prefix="ping") as pool:
                futures = [pool.submit(self._run_job, job) for job in self._jobs]
                for future in as_completed(futures):
                    done += 1
                    try:
                        item = future.result()
                    except Exception:  # noqa: BLE001
                        log.exception("Ping future failed")
                        continue
                    if item is None:
                        continue
                    self.result.emit(item[0], item[1])
                    self.progress.emit(done, total)
        except Exception:  # noqa: BLE001
            log.exception("Ping worker crashed")


class PingManager(QObject):
    """Owns at most one PingWorker and exposes GUI-friendly signals."""

    result = Signal(str, object)
    progress = Signal(int, int)
    batch_started = Signal(int)
    batch_finished = Signal(bool)  # cancelled?

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._worker: Optional[PingWorker] = None

    @property
    def is_running(self) -> bool:
        return self._worker is not None

    def start(self, jobs: list[PingJob], concurrency: int, timeout_ms: int, count: int) -> bool:
        if self._worker is not None or not jobs:
            return False
        worker = PingWorker(jobs, concurrency, timeout_ms, count, self)
        worker.result.connect(self.result)
        worker.progress.connect(self.progress)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self.batch_started.emit(len(jobs))
        worker.start()
        return True

    def stop(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def shutdown(self, timeout_ms: int = 5000) -> None:
        worker = self._worker
        if worker is None:
            return
        worker.cancel()
        if not worker.wait(timeout_ms):
            log.warning("Ping worker did not stop in time")

    def _on_worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        cancelled = bool(worker and worker.was_cancelled)
        if worker is not None:
            worker.deleteLater()
        self.batch_finished.emit(cancelled)
