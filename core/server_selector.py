"""Ranking strategies for the optional "Find Best Server" feature.

Only servers that passed the application's own connectivity test (status
ONLINE, with a measured latency and a usable config) are ever considered.
Nothing here connects automatically; the caller just receives a ranking.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from core.server_model import PingStatus, Server
from utils.formatting import format_ping, format_speed


class Strategy(str, Enum):
    LOWEST_PING = "lowest_ping"
    HIGHEST_SPEED = "highest_speed"
    BALANCED = "balanced"
    HIGHEST_SCORE = "highest_score"


STRATEGY_LABELS = {
    Strategy.LOWEST_PING: "Lowest actual ping",
    Strategy.HIGHEST_SPEED: "Highest reported speed",
    Strategy.BALANCED: "Best combination of speed and latency",
    Strategy.HIGHEST_SCORE: "Highest VPN Gate score",
}


@dataclass
class RankedServer:
    server: Server
    metric: str


def eligible(servers: list[Server]) -> list[Server]:
    return [
        s for s in servers
        if s.status == PingStatus.ONLINE and s.actual_ping_ms is not None and s.has_config
    ]


def _percentile_ranks(values: list[float]) -> list[float]:
    """Map values to 0..1 by rank (ties share their average rank); robust to outliers."""
    n = len(values)
    if n == 1:
        return [1.0]
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2
        for k in range(i, j + 1):
            ranks[order[k]] = average / (n - 1)
        i = j + 1
    return ranks


def rank(servers: list[Server], strategy: Strategy, limit: Optional[int] = None) -> list[RankedServer]:
    """Return eligible servers, best first."""
    pool = eligible(servers)
    if not pool:
        return []

    def describe(s: Server) -> str:
        return f"{format_ping(s.actual_ping_ms)} · {format_speed(s.speed_mbps)} Mbps · score {s.score:,}"

    if strategy == Strategy.LOWEST_PING:
        ordered = sorted(pool, key=lambda s: (s.actual_ping_ms, -s.speed_bps))
    elif strategy == Strategy.HIGHEST_SPEED:
        ordered = sorted(pool, key=lambda s: (-s.speed_bps, s.actual_ping_ms))
    elif strategy == Strategy.HIGHEST_SCORE:
        ordered = sorted(pool, key=lambda s: (-s.score, s.actual_ping_ms))
    else:
        speed_rank = _percentile_ranks([s.speed_bps for s in pool])
        ping_rank = _percentile_ranks([-(s.actual_ping_ms or 0.0) for s in pool])  # low ping -> high rank
        combined = {id(s): 0.5 * speed_rank[i] + 0.5 * ping_rank[i] for i, s in enumerate(pool)}
        ordered = sorted(pool, key=lambda s: (-combined[id(s)], s.actual_ping_ms))

    ranked = [RankedServer(s, describe(s)) for s in ordered]
    return ranked[:limit] if limit else ranked


def find_best(servers: list[Server], strategy: Strategy) -> Optional[Server]:
    ranked = rank(servers, strategy, 1)
    return ranked[0].server if ranked else None
