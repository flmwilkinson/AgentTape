"""Scouts queue candidates in Redis; the window stores them."""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import ClassVar

import pytest
from discovery.enums import DiscoverySource
from discovery.promoter import run_promoter
from discovery.scouts.base import QUEUE, Candidate, Scout, queue_candidates
from discovery.window import store_candidates
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_reset_data")]


class _Scout(Scout):
    name: ClassVar[str] = "_canned"
    interval_seconds: ClassVar[int] = 1

    async def discover(self) -> AsyncIterator[Candidate]:
        for sid in ("a/one", "b|two", "a/one"):
            yield Candidate(DiscoverySource.GITHUB, sid, {"description": f"é {sid}"})


async def _collect(settings, client) -> None:
    scout = _Scout(settings)
    try:
        async for batch in scout.batches():
            await queue_candidates(client, batch)
    finally:
        await scout.aclose()


async def _stored(session) -> list[tuple[str, str]]:
    rows = await session.execute(
        text("SELECT source_id, raw_payload->>'description' FROM discovery_candidates ORDER BY 1")
    )
    return [tuple(r) for r in rows]


async def test_candidates_are_queued_once_and_stored_once(session, settings_with_db, real_redis):
    await _collect(settings_with_db, real_redis)
    assert await _stored(session) == []
    assert await store_candidates(session, real_redis) == {"candidates": 2, "inserted": 2}
    assert await real_redis.hlen(QUEUE) == 0
    # Seen again next hour: no new rows.
    await _collect(settings_with_db, real_redis)
    assert (await store_candidates(session, real_redis))["inserted"] == 0
    assert await _stored(session) == [("a/one", "é a/one"), ("b|two", "é b|two")]


async def test_promoter_leaves_the_rest_when_out_of_time(session, settings_with_db, real_redis):
    await _collect(settings_with_db, real_redis)
    await store_candidates(session, real_redis)
    out = await run_promoter(session, settings_with_db, max_seconds=0)
    assert (out["admitted"], out["rejected"]) == (0, 0)
    out = await run_promoter(session, settings_with_db, max_seconds=60)
    assert out["admitted"] + out["rejected"] == 2
