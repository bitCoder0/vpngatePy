"""Human-readable formatting helpers."""
from __future__ import annotations

from typing import Optional

_DASH = "—"


def flag_emoji(code: str) -> str:
    """Convert an ISO-3166 alpha-2 code into a flag emoji (regional indicators)."""
    code = (code or "").upper()
    if len(code) != 2 or not code.isascii() or not code.isalpha():
        return "🏳"
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code)


def format_bytes(value: Optional[int]) -> str:
    if value is None or value < 0:
        return _DASH
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if size < 1024 or unit == "PB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return _DASH  # pragma: no cover


def format_uptime(milliseconds: Optional[int]) -> str:
    if milliseconds is None or milliseconds < 0:
        return _DASH
    seconds = milliseconds // 1000
    days, rest = divmod(seconds, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3_600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_ping(milliseconds: Optional[float]) -> str:
    if milliseconds is None:
        return _DASH
    return f"{milliseconds:.0f} ms"


def format_speed(mbps: Optional[float]) -> str:
    if mbps is None:
        return _DASH
    return f"{mbps:.1f}"


def format_number(value: Optional[int]) -> str:
    if value is None:
        return _DASH
    return f"{value:,}"
