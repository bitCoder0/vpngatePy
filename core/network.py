"""Public IP lookup (used to prove the tunnel is actually routing traffic)."""
from __future__ import annotations

import ipaddress
import time
from typing import Callable, Optional

import requests

from config.constants import APP_DISPLAY_NAME, APP_VERSION, PUBLIC_IP_SERVICES
from utils.logger import get_logger

log = get_logger("network")


def fetch_public_ip(
    timeout: float = 8.0,
    attempts: int = 3,
    delay: float = 2.0,
    cancel: Optional[Callable[[], bool]] = None,
) -> str:
    """Return the current public IP address as reported by an HTTPS service.

    Raises ``RuntimeError`` if no service produced a valid address.
    """
    headers = {"User-Agent": f"{APP_DISPLAY_NAME}/{APP_VERSION}"}
    last_error = "no service answered"
    for attempt in range(attempts):
        for url in PUBLIC_IP_SERVICES:
            if cancel and cancel():
                raise RuntimeError("cancelled")
            try:
                resp = requests.get(url, timeout=timeout, headers=headers)
                resp.raise_for_status()
                return str(ipaddress.ip_address(resp.text.strip()))
            except (requests.RequestException, ValueError) as exc:
                last_error = f"{type(exc).__name__}"
                log.debug("Public IP lookup via %s failed: %s", url, exc)
        if attempt < attempts - 1:
            time.sleep(delay)
    raise RuntimeError(f"Could not determine the public IP ({last_error}).")
