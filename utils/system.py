"""Operating-system helpers (privileges, subprocess flags, elevation)."""
from __future__ import annotations

import os
import subprocess
import sys

from utils.logger import get_logger

log = get_logger("system")

IS_WINDOWS = sys.platform == "win32"


def is_admin() -> bool:
    """True if the process has administrator (Windows) or root privileges."""
    if IS_WINDOWS:
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - any failure means "assume not admin"
            return False
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and geteuid() == 0


def no_window_flags() -> int:
    """Subprocess creation flags that stop a console window from flashing up."""
    if IS_WINDOWS:
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def relaunch_as_admin() -> bool:
    """Ask Windows (UAC) to start a new elevated copy of this application.

    Returns True if the elevation request was accepted; the caller should then
    quit the current (non-elevated) instance.
    """
    if not IS_WINDOWS:
        return False
    try:
        import ctypes

        if getattr(sys, "frozen", False):
            executable = sys.executable
            params = subprocess.list2cmdline(sys.argv[1:])
        else:
            executable = sys.executable
            pythonw = os.path.join(os.path.dirname(executable), "pythonw.exe")
            if os.path.isfile(pythonw):
                executable = pythonw
            params = subprocess.list2cmdline([os.path.abspath(sys.argv[0])] + sys.argv[1:])
        result = ctypes.windll.shell32.ShellExecuteW(  # type: ignore[attr-defined]
            None, "runas", executable, params, os.getcwd(), 1
        )
        return int(result) > 32
    except Exception:  # noqa: BLE001
        log.exception("Elevation request failed")
        return False
