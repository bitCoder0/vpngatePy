"""VPN Gate Manager - entry point.

Run with:  python main.py
(OpenVPN needs Administrator rights on Windows: start from an elevated terminal
or use the in-app "Restart as Administrator" button.)
"""
from __future__ import annotations

import os
import sys
import threading

# Make imports work no matter where the script is launched from.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from config.constants import APP_DISPLAY_NAME, APP_VERSION  # noqa: E402
from gui.main_window import MainWindow  # noqa: E402
from gui.styles import apply_theme  # noqa: E402
from utils.logger import get_logger, setup_logging  # noqa: E402
from utils.settings import Settings  # noqa: E402


def _install_exception_hooks() -> None:
    log = get_logger("main")

    def handle(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))

    def handle_thread(args: threading.ExceptHookArgs) -> None:
        log.critical("Unhandled exception in thread %s", args.thread.name if args.thread else "?",
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = handle
    threading.excepthook = handle_thread


def main() -> int:
    setup_logging()
    _install_exception_hooks()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_theme(app)

    try:
        settings = Settings()
        window = MainWindow(settings)
    except Exception as exc:  # noqa: BLE001
        get_logger("main").exception("Failed to start")
        QMessageBox.critical(None, APP_DISPLAY_NAME, f"The application could not start:\n{exc}")
        return 1

    window.show()
    window.startup()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
