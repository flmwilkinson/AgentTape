"""Discovery's turn in each update.

Scouts look for new agents around the clock and leave what they find in
Redis. When ingestion has woken the database (it sets ``cycle:collected``,
see ``ingestion.update``) this stores the finds and runs the promoter.

The Hacker News scout alone used to query the database every five
minutes, exactly the pause Neon needs before it suspends.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from discovery.db import session_factory
from discovery.enums import DiscoverySource
from discovery.promoter import run_promoter
from discovery.scouts.base import Candidate, insert_candidates

log = logging.getLogger(__name__)

POLL_SECONDS = 5  # reads Redis only
CANDIDATES = "pending:candidates"


async def add_candidates(redis_client: Any, candidates: Sequence[Candidate]) -> None:
    fields = {
        f"{c.source.value}|{c.source_id}": json.dumps(c.raw_payload, default=str)
        for c in candidates
    }
    if fields:
        await redis_client.hset(CANDIDATES, mapping=fields)


async def run_forever(redis_client: Any) -> None:
    tried: str | None = None
    while True:
        try:
            collected = await redis_client.get("cycle:collected")
            promoted = await redis_client.get("cycle:promoted")
            # Once per update, even if it fails: retrying in a loop would
            # keep the database awake.
            if collected and collected != tried and (promoted is None or promoted < collected):
                tried = collected
                await run_cycle(redis_client)
        except Exception:  # noqa: BLE001
            log.exception("discovery update failed; waiting for the next one")
        await asyncio.sleep(POLL_SECONDS)


async def run_cycle(redis_client: Any) -> dict[str, Any]:
    waiting = await redis_client.hgetall(CANDIDATES)
    found = []
    for name, payload in waiting.items():
        source, source_id = name.split("|", 1)
        found.append(Candidate(DiscoverySource(source), source_id, json.loads(payload)))
    async with session_factory()() as session:
        inserted = await insert_candidates(session, found)
        await session.commit()
        if waiting:
            await redis_client.hdel(CANDIDATES, *waiting)
        out = {"found": len(found), "new": inserted, **await run_promoter(session)}
    await redis_client.set("cycle:promoted", datetime.now(UTC).isoformat())
    log.info("discovery update: %s", out)
    return out
