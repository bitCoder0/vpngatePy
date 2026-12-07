"""Generic background task runner built on QThread.

Workers never touch widgets; they only emit signals, which Qt delivers to the
GUI thread through queued connections. Exceptions never escape ``run``.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QThread, Signal

from utils.logger import get_logger

log = get_logger("tasks")


class TaskContext:
    """Handed to the task function so it can report progress and honour cancellation."""

    def __init__(self, worker: "TaskWorker") -> None:
        self._worker = worker

    def report(self, done: int, total: int) -> None:
        self._worker.progress.emit(int(done), int(total))

    def is_cancelled(self) -> bool:
        return self._worker.is_cancelled()


class TaskWorker(QThread):
    """Run ``fn(ctx)`` on a background thread and report the outcome via signals."""

    progress = Signal(int, int)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn: Callable[[TaskContext], Any], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._fn = fn
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:  # noqa: D401 - Qt override
        try:
            result = self._fn(TaskContext(self))
        except Exception as exc:  # noqa: BLE001 - a worker must never crash the app
            if self._cancel.is_set():
                self.cancelled.emit()
                return
            log.warning("Background task failed: %s", exc, exc_info=not str(exc))
            message = str(exc) or type(exc).__name__
            self.failed.emit(message)
            return
        if self._cancel.is_set():
            self.cancelled.emit()
        else:
            self.succeeded.emit(result)
