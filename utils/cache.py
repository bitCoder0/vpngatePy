"""Persistence of the most recently loaded server list.

The server list is saved after every successful fetch so that it is shown
immediately on the next launch and remains usable offline. Serialisation is
JSON; only the static relay attributes are stored - transient latency-test
results are reset when the cache is loaded so they are re-measured each session.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
from pathlib import Path
from typing import Iterable, Optional

from core.server_model import PingStatus, Server
from utils.settings import app_data_dir

log = logging.getLogger("vpngate.cache")

CACHE_FILE = "servers.json"


def save_servers(servers: Iterable[Server], path: Optional[Path] = None) -> bool:
    """Persist *servers* to disk. Returns True on success, False on failure."""
    target = path or (app_data_dir() / CACHE_FILE)
    try:
        payload = [dataclasses.asdict(s) for s in servers]
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        log.warning("Could not save server cache: %s", exc)
        return False
    log.info("Saved %d servers to %s", len(payload), target)
    return True


def load_servers(path: Optional[Path] = None) -> list[Server]:
    """Load previously saved servers, or an empty list if none/invalid."""
    target = path or (app_data_dir() / CACHE_FILE)
    if not target.exists():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("cache root must be a list")
    except (OSError, ValueError) as exc:
        log.warning("Could not read server cache (%s); ignoring it.", exc)
        return []
    fields = set(Server.__dataclass_fields__)
    servers: list[Server] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            server = Server(**{k: item[k] for k in fields if k in item})
        except (TypeError, ValueError):
            continue
        # Transient test results are not meaningful across launches.
        server.actual_ping_ms = None
        server.status = PingStatus.UNTESTED
        server.status_detail = ""
        server.tcp_ms = None
        servers.append(server)
    log.info("Loaded %d servers from cache", len(servers))
    return servers
