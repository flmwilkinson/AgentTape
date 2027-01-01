"""What discovery does in the hourly database window."""
from __future__ import annotations

import json
import logging
from typing import Any

import redis.asyncio as redis_async
from sqlalchemy.ext.asyncio import AsyncSession

from discovery.config import get_settings
from discovery.db import session_factory
from discovery.enrichment import embed_listings
from discovery.enums import DiscoverySource
from discovery.promoter import run_promoter
from discovery.scouts.base import QUEUE, Candidate, insert_candidates

log = logging.getLogger(__name__)

# Admissions call outside services, so they get a time limit; the rest
# wait for the next window.
PROMOTER_SECONDS = 240


async def store_candidates(session: AsyncSession, redis_client: Any) -> dict[str, int]:
    """Move queued candidates into Postgres. Re-storing one is a no-op,
    so they leave the queue only after the commit."""
    queued: dict[str, str] = await redis_client.hgetall(QUEUE)
    found = []
    for key, payload in queued.items():
        source, source_id = key.split("|", 1)
        found.append(Candidate(DiscoverySource(source), source_id, json.loads(payload)))
    inserted = await insert_candidates(session, found)
    await session.commit()
    if queued:
        await redis_client.hdel(QUEUE, *queued)
    return {"candidates": len(queued), "inserted": inserted}


async def handle_window(command: dict[str, Any]) -> dict[str, Any]:
    client = redis_async.from_url(get_settings().redis_url, decode_responses=True)
    try:
        async with session_factory()() as session:
            stored = await store_candidates(session, client)
            promoted = await run_promoter(session, max_seconds=PROMOTER_SECONDS)
            embedded = await embed_listings(session, get_settings())
        return {**stored, **promoted, "embedded": embedded}
    finally:
        await client.aclose()
