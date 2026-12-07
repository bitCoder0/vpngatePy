"""Persistent JSON settings and favourites.

Settings are stored in ``%APPDATA%\\VPNGateManager\\settings.json`` on Windows
(and in the platform equivalent elsewhere). Only known keys with the expected
type are loaded, so a hand-edited or corrupt file can never inject odd values.
Writes are atomic (temp file + ``os.replace``).
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

APP_NAME = "VPNGateManager"
log = logging.getLogger("vpngate.settings")


def app_data_dir() -> Path:
    """Return (and create) the per-user application data directory."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    directory = base / APP_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


DEFAULTS: dict[str, Any] = {
    # OpenVPN
    "openvpn_path": "",
    "connect_timeout_s": 60,
    "route_all_traffic": True,
    # Ping testing
    "ping_timeout_ms": 2000,
    "ping_count": 2,
    "ping_concurrency": 24,
    "auto_test_after_refresh": False,
    # Filters / sorting (search text is intentionally not persisted)
    "filter_country": "",
    "filter_min_speed": 0.0,
    "filter_max_ping": 0,
    "filter_hide_unreachable": False,
    "filter_only_tested": False,
    "filter_only_favorites": False,
    "sort_index": 0,
    # Misc
    "best_strategy": "balanced",
    "notice_accepted": False,
    "geometry": "",
    "favorites": [],
}


def _coerce(key: str, value: Any) -> Any:
    """Return *value* if it matches the type of the default, else the default."""
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, int):
        return value if isinstance(value, int) and not isinstance(value, bool) else default
    if isinstance(default, float):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return default
    if isinstance(default, str):
        return value if isinstance(value, str) else default
    if isinstance(default, list):
        if isinstance(value, list):
            return [v for v in value if isinstance(v, str)]
        return []
    return default


class Settings:
    """Thread-safe key/value store backed by a JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or (app_data_dir() / "settings.json")
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
        self._favorites: set[str] = set()
        self.load()

    # ------------------------------------------------------------------ io
    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> None:
        with self._lock:
            if not self._path.exists():
                return
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("settings root must be an object")
            except (OSError, ValueError) as exc:
                log.warning("Could not read settings (%s); using defaults.", exc)
                try:
                    self._path.replace(self._path.with_suffix(".json.bak"))
                except OSError:
                    pass
                return
            for key in DEFAULTS:
                if key in raw:
                    self._data[key] = _coerce(key, raw[key])
            self._favorites = set(self._data["favorites"])

    def save(self) -> None:
        with self._lock:
            self._data["favorites"] = sorted(self._favorites)
            tmp = self._path.with_suffix(".json.tmp")
            try:
                tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
                os.replace(tmp, self._path)
            except OSError as exc:
                log.error("Could not save settings: %s", exc)

    # ---------------------------------------------------------------- access
    def get(self, key: str) -> Any:
        with self._lock:
            return self._data[key]

    def set(self, key: str, value: Any, save: bool = True) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        with self._lock:
            self._data[key] = _coerce(key, value)
            if save:
                self.save()

    def set_many(self, values: dict[str, Any]) -> None:
        with self._lock:
            for key, value in values.items():
                if key in DEFAULTS:
                    self._data[key] = _coerce(key, value)
            self.save()

    # ------------------------------------------------------------- favourites
    def is_favorite(self, ip: str) -> bool:
        with self._lock:
            return ip in self._favorites

    def toggle_favorite(self, ip: str) -> bool:
        """Toggle a favourite; returns the new state."""
        with self._lock:
            if ip in self._favorites:
                self._favorites.discard(ip)
                state = False
            else:
                self._favorites.add(ip)
                state = True
            self.save()
            return state
