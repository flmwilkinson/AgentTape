"""WebSocket connection limits.

One cap: 30 open connections per IP, across all streams. It used to be
one per stream, which refused anyone with two tabs open or sharing an
address with another visitor, and the refused page retried forever.

Implemented as in-process counters keyed by IP.
Single-process state — fine for the single-replica realtime container
we deploy to. For HA we'd front the counters with Redis.

Also exposes a global ``connection_count()`` so the /admin status page
in apps/api can fetch live WS attachment numbers via /admin/stats.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass


@dataclass
class _Counters:
    per_ip: dict[str, int]
    total: int


_state = _Counters(per_ip=defaultdict(int), total=0)
_lock = asyncio.Lock()

PER_IP_LIMIT = 30


class WSLimitExceeded(Exception):  # noqa: N818 — public name, imported by main
    pass


@asynccontextmanager
async def reserve(ip: str) -> AsyncIterator[None]:
    """Reserve a connection slot, yield, release on exit."""
    async with _lock:
        if _state.per_ip[ip] >= PER_IP_LIMIT:
            raise WSLimitExceeded(f"limit of {PER_IP_LIMIT} connections reached")
        _state.per_ip[ip] += 1
        _state.total += 1
    try:
        yield
    finally:
        async with _lock:
            _state.per_ip[ip] -= 1
            if _state.per_ip[ip] <= 0:
                del _state.per_ip[ip]
            _state.total -= 1


def connection_count() -> dict[str, int]:
    """Snapshot for the admin stats endpoint."""
    return {
        "total": _state.total,
        "ips": len(_state.per_ip),
    }
