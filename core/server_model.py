"""Data model for a VPN Gate relay and the result of a latency test."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import cached_property
from typing import Optional

from core.ovpn_config import ConfigInfo, describe_config


class PingStatus(str, Enum):
    UNTESTED = "Untested"
    TESTING = "Testing…"
    ONLINE = "Online"
    TIMEOUT = "Timeout"
    BLOCKED = "ICMP blocked"
    ERROR = "Error"


STATUS_ORDER = {
    PingStatus.ONLINE: 0,
    PingStatus.BLOCKED: 1,
    PingStatus.TESTING: 2,
    PingStatus.UNTESTED: 3,
    PingStatus.TIMEOUT: 4,
    PingStatus.ERROR: 5,
}


@dataclass
class PingResult:
    """Outcome of one latency probe (produced by the ping manager)."""

    status: PingStatus
    ms: Optional[float] = None
    detail: str = ""
    tcp_ms: Optional[float] = None


@dataclass(eq=False)
class Server:
    """A single public VPN Gate relay. Identity is the IP address."""

    hostname: str
    ip: str
    country: str
    country_code: str
    score: int
    reported_ping: Optional[int]
    speed_bps: int
    sessions: int
    uptime_ms: int
    total_users: int
    total_traffic: int
    operator: str
    config_b64: str
    config: str

    # Application-measured data
    actual_ping_ms: Optional[float] = None
    status: PingStatus = PingStatus.UNTESTED
    status_detail: str = ""
    tcp_ms: Optional[float] = None

    @property
    def speed_mbps(self) -> float:
        return self.speed_bps / 1_000_000

    @property
    def has_config(self) -> bool:
        return bool(self.config)

    @cached_property
    def config_info(self) -> ConfigInfo:
        return describe_config(self.config)

    @property
    def tested(self) -> bool:
        return self.status not in (PingStatus.UNTESTED, PingStatus.TESTING)

    @property
    def reachable(self) -> bool:
        return self.status == PingStatus.ONLINE

    @property
    def display_name(self) -> str:
        return self.hostname or self.ip

    def reset_test(self) -> None:
        self.actual_ping_ms = None
        self.status = PingStatus.UNTESTED
        self.status_detail = ""
        self.tcp_ms = None

    def apply_result(self, result: PingResult) -> None:
        self.actual_ping_ms = result.ms
        self.status = result.status
        self.status_detail = result.detail
        self.tcp_ms = result.tcp_ms
