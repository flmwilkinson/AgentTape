"""What ingestion does in the hourly database window."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from ingestion import queue
from ingestion.config import get_settings
from ingestion.db import session_factory
from ingestion.integrity import run_integrity_checks
from ingestion.sources.base import load_admitted_agents, open_redis
from ingestion.tiers import INGESTOR_BY_NAME

log = logging.getLogger(__name__)

# Names of ingestors waiting for a window to run in.
DIRECT = "q:direct"
DIRECT_TIMEOUT_S = 240


async def _run_direct(redis_client: Any) -> dict[str, Any]:
    """Ingestors that match and write benchmark tables themselves need
    the database, so the daily tier leaves their names here."""
    names = [n for n in await redis_client.smembers(DIRECT) if n in INGESTOR_BY_NAME]
    if not names:
        return {}
    async with session_factory()() as session:
        agents = await load_admitted_agents(session)

    async def one(name: str) -> tuple[str, Any]:
        ing = INGESTOR_BY_NAME[name](get_settings())
        try:
            async with session_factory()() as session:
                stats: Any = await asyncio.wait_for(
                    ing.run(session, agents, redis_client), DIRECT_TIMEOUT_S
                )
        except Exception as e:
            # One failure waits for tomorrow's run; it can't be left to
            # stretch every window until then.
            log.exception("ingestor %s failed", name)
            stats = {"error": f"{type(e).__name__}: {e}"[:200]}
        finally:
            await ing.aclose()
        await redis_client.srem(DIRECT, name)
        return name, stats

    return dict(await asyncio.gather(*(one(n) for n in names)))


async def handle_window(command: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    redis_client = await open_redis(settings)
    try:
        async with session_factory()() as session:
            flushed = await queue.flush(session, redis_client)
        direct = await _run_direct(redis_client)
        if direct:
            # Store what they queued now, not an hour from now.
            async with session_factory()() as session:
                more = await queue.flush(session, redis_client, budget_s=60)
            flushed = {**more, **{k: flushed[k] + more[k] for k in ("stored", "repeats")}}
        async with session_factory()() as session:
            integrity = await run_integrity_checks(session, redis_client, settings)
            reseeded = await queue.reseed_if_due(session, redis_client)
            agents = await load_admitted_agents(session)
        await queue.cache_agents(redis_client, agents)
        return {
            **flushed,
            "direct": direct,
            "integrity": integrity,
            "reseeded": reseeded,
            "agents": len(agents),
        }
    finally:
        await redis_client.aclose()
