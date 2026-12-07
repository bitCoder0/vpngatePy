"""Client for the official VPN Gate CSV API (https://www.vpngate.net/api/iphone/).

The response looks like::

    *vpn_servers
    #HostName,IP,Score,Ping,Speed,CountryLong,CountryShort,NumVpnSessions,Uptime,...
    public-vpn-1,1.2.3.4,1234,12,98765432,Japan,JP,...,<base64 .ovpn>
    ...
    *

The first line and the trailing ``*`` are markers, the ``#`` line is the header.
Every record is validated individually; malformed records are skipped and
counted, never fatal.
"""
from __future__ import annotations

import base64
import binascii
import csv
import ipaddress
import re
from dataclasses import dataclass
from typing import Callable, Optional

import requests

from config.constants import APP_DISPLAY_NAME, APP_VERSION, VPNGATE_API_URL
from core.server_model import Server
from utils.logger import get_logger

log = get_logger("api")

CONNECT_TIMEOUT = 8
READ_TIMEOUT = 20
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
MAX_CONFIG_BYTES = 256 * 1024

DEFAULT_HEADER = [
    "hostname", "ip", "score", "ping", "speed", "countrylong", "countryshort",
    "numvpnsessions", "uptime", "totalusers", "totaltraffic", "logtype",
    "operator", "message", "openvpn_configdata_base64",
]

_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,127}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

ProgressCallback = Callable[[int, int], None]


class ApiError(Exception):
    """A user-presentable error while talking to the VPN Gate API."""


@dataclass
class FetchResult:
    servers: list[Server]
    skipped: int
    total_rows: int


# ------------------------------------------------------------------ parsing
def _clean_text(value: str, limit: int = 64) -> str:
    return _CONTROL_RE.sub("", value or "").strip()[:limit]


def _to_int(value: object, default: int = 0) -> int:
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError, OverflowError):
        return default
    return number if number >= 0 else default


def decode_config(b64: str) -> str:
    """Decode a Base64 OpenVPN configuration; raises ValueError if invalid."""
    compact = "".join((b64 or "").split())
    if not compact:
        raise ValueError("empty configuration")
    compact += "=" * (-len(compact) % 4)
    try:
        raw = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"invalid Base64: {exc}") from exc
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError("configuration too large")
    if b"\x00" in raw:
        raise ValueError("configuration contains binary data")
    text = raw.decode("utf-8", errors="replace")
    if "remote" not in text:
        raise ValueError("configuration has no remote entry")
    return text


def parse_record(row: dict[str, str]) -> Server:
    """Validate and convert one CSV record. Raises ValueError for bad records."""
    try:
        address = ipaddress.ip_address((row.get("ip") or "").strip())
    except ValueError as exc:
        raise ValueError("invalid IP address") from exc
    if not address.is_global:
        raise ValueError("non-public IP address")

    config_b64 = "".join((row.get("openvpn_configdata_base64") or "").split())
    config = decode_config(config_b64)

    hostname = (row.get("hostname") or "").strip()
    if not _HOSTNAME_RE.match(hostname):
        hostname = ""

    code = (row.get("countryshort") or "").strip().upper()
    if not (len(code) == 2 and code.isascii() and code.isalpha()):
        code = "??"

    ping_raw = (row.get("ping") or "").strip()
    reported_ping = _to_int(ping_raw, -1) if ping_raw.isdigit() else -1

    return Server(
        hostname=hostname,
        ip=str(address),
        country=_clean_text(row.get("countrylong") or "") or "Unknown",
        country_code=code,
        score=_to_int(row.get("score")),
        reported_ping=reported_ping if reported_ping >= 0 else None,
        speed_bps=_to_int(row.get("speed")),
        sessions=_to_int(row.get("numvpnsessions")),
        uptime_ms=_to_int(row.get("uptime")),
        total_users=_to_int(row.get("totalusers")),
        total_traffic=_to_int(row.get("totaltraffic")),
        operator=_clean_text(row.get("operator") or ""),
        config_b64=config_b64,
        config=config,
    )


def parse_servers(text: str) -> FetchResult:
    """Parse the CSV body returned by the API."""
    header: Optional[list[str]] = None
    servers: dict[str, Server] = {}
    total_rows = 0
    skipped = 0

    for line in text.lstrip("\ufeff").splitlines():
        line = line.strip()
        if not line or line.startswith("*"):
            continue  # blank line or "*vpn_servers" / "*" markers
        if line.startswith("#"):
            try:
                header = [h.strip().lower() for h in next(csv.reader([line[1:]]))]
            except (csv.Error, StopIteration):
                header = None
            continue
        if line.startswith("<"):
            continue  # HTML error pages etc. are never valid records
        total_rows += 1
        try:
            values = next(csv.reader([line]))
            columns = header or DEFAULT_HEADER
            if len(values) < len(columns):
                raise ValueError("incomplete record")
            record = dict(zip(columns, values))
            server = parse_record(record)
            servers.setdefault(server.ip, server)  # de-duplicate by IP
        except (ValueError, csv.Error, StopIteration) as exc:
            skipped += 1
            log.debug("Skipping record: %s", exc)

    if not servers:
        if total_rows:
            raise ApiError(
                f"VPN Gate returned {total_rows} records but none of them were valid."
            )
        raise ApiError("VPN Gate returned an unexpected response (not the expected CSV list).")
    log.info("Parsed %d servers (%d skipped)", len(servers), skipped)
    return FetchResult(servers=list(servers.values()), skipped=skipped, total_rows=total_rows)


# ---------------------------------------------------------------- networking
def fetch_servers(
    url: str = VPNGATE_API_URL,
    *,
    progress: Optional[ProgressCallback] = None,
    cancel: Optional[Callable[[], bool]] = None,
) -> FetchResult:
    """Download and parse the VPN Gate server list.

    *progress* receives ``(bytes_done, bytes_total)`` (total is 0 if unknown).
    *cancel* is polled between chunks; if it returns True the download aborts.
    TLS certificate verification is always enabled.
    """
    if not url.lower().startswith("https://"):
        raise ApiError("Refusing to download the server list over a non-HTTPS connection.")

    headers = {"User-Agent": f"{APP_DISPLAY_NAME}/{APP_VERSION}"}
    chunks: list[bytes] = []
    done = 0
    try:
        with requests.get(url, stream=True, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), headers=headers) as resp:
            resp.raise_for_status()
            total = _to_int(resp.headers.get("Content-Length"))
            if total > MAX_DOWNLOAD_BYTES:
                raise ApiError("The server list is unreasonably large; download aborted.")
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if cancel and cancel():
                    raise ApiError("Download cancelled.")
                if not chunk:
                    continue
                chunks.append(chunk)
                done += len(chunk)
                if done > MAX_DOWNLOAD_BYTES:
                    raise ApiError("The server list is unreasonably large; download aborted.")
                if progress:
                    progress(done, total)
    except ApiError:
        raise
    except requests.exceptions.SSLError as exc:
        raise ApiError(
            "TLS certificate verification failed for vpngate.net. "
            "Check your system clock and any proxy/antivirus HTTPS inspection."
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise ApiError("The VPN Gate API timed out. It may be overloaded - try again shortly.") from exc
    except requests.exceptions.ConnectionError as exc:
        raise ApiError(
            "Could not reach the VPN Gate API. Check your internet connection, "
            "firewall or proxy settings."
        ) from exc
    except requests.exceptions.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "?"
        raise ApiError(f"The VPN Gate API answered with HTTP {status}.") from exc
    except requests.exceptions.RequestException as exc:
        raise ApiError(f"Network error while contacting VPN Gate: {exc}") from exc

    text = b"".join(chunks).decode("utf-8", errors="replace")
    return parse_servers(text)
