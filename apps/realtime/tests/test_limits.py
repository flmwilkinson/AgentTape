"""Who may connect, and when a slot is given back."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from realtime import limits, main
from realtime.config import Settings
from realtime.connection import Connection

pytestmark = pytest.mark.asyncio


class FakeSocket:
    """Stays connected until ``leave`` is called."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self._left = asyncio.Event()

    def leave(self) -> None:
        self._left.set()

    async def receive(self) -> dict[str, Any]:
        await self._left.wait()
        return {"type": "websocket.disconnect"}

    async def send_json(self, frame: dict[str, Any]) -> None:
        if self._left.is_set():
            raise RuntimeError("socket is closed")
        self.sent.append(frame)


async def test_several_tabs_from_one_address_can_connect():
    async with limits.reserve("1.2.3.4"), limits.reserve("1.2.3.4"):
        assert limits.connection_count() == {"total": 2, "ips": 1}
    assert limits.connection_count() == {"total": 0, "ips": 0}


async def test_one_address_cannot_take_unlimited_connections(monkeypatch):
    monkeypatch.setattr(limits, "PER_IP_LIMIT", 2)
    async with limits.reserve("1.2.3.4"), limits.reserve("1.2.3.4"):
        with pytest.raises(limits.WSLimitExceeded):
            async with limits.reserve("1.2.3.4"):
                pass
        async with limits.reserve("5.6.7.8"):
            pass
    assert limits.connection_count() == {"total": 0, "ips": 0}


async def test_forwarding_ends_as_soon_as_the_visitor_leaves():
    # A heartbeat far longer than the test: only noticing the disconnect
    # itself can end this in time.
    conn = Connection([], settings=Settings(heartbeat_seconds=60))
    socket = FakeSocket()
    task = asyncio.create_task(main._forward_ws(conn, socket))  # type: ignore[arg-type]
    conn.push({"type": "event", "i": 1})
    await asyncio.sleep(0.05)
    assert socket.sent == [{"type": "event", "i": 1}]

    socket.leave()
    await asyncio.wait_for(task, timeout=1)
