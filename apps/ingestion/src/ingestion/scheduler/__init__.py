"""Three independent APScheduler instances — one per tier.

Why three schedulers and not one with three jobs:
- Independent failure: a stuck SLOW benchmark scrape can't tie up the
  thread pool serving FAST.
- Independent backpressure: each scheduler has its own ``misfire_grace_time``
  and ``max_instances``, so we can be lenient on SLOW without making
  FAST ticks pile up if the loop slips.
- Independent observability: per-tier logs and per-tier ``running``
  state cleanly mapped to a /status endpoint later.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.interval import IntervalTrigger  # type: ignore[import-untyped]

from ingestion.config import Settings, get_settings
from ingestion.db import session_factory
from ingestion.queue import cache_agents, cached_agents
from ingestion.sources.base import AgentRow, Ingestor, load_admitted_agents, open_redis
from ingestion.tiers import FAST, MEDIUM, SLOW, TierName
from ingestion.window import DIRECT

log = logging.getLogger(__name__)


async def agents_to_collect(redis_client: Any) -> list[AgentRow]:
    """The list left by the last database window. Only a fresh Redis has
    none, and then it is worth one trip to the database."""
    agents = await cached_agents(redis_client)
    if agents is None:
        async with session_factory()() as session:
            agents = await load_admitted_agents(session)
        await cache_agents(redis_client, agents)
    return agents


async def run_tier(
    settings: Settings, tier_name: str, ingestor_classes: list[type[Ingestor]]
) -> dict[str, Any]:
    """One pass of every ingestor in a tier, in parallel.

    Collects into the Redis queue. Ingestors that need the database are
    booked into the next window instead of run here.
    """
    log.info("tier %s tick starting", tier_name)
    redis_client = await open_redis(settings)
    try:
        direct = [c.name for c in ingestor_classes if c.needs_database]
        if direct:
            await redis_client.sadd(DIRECT, *direct)

        agents = await agents_to_collect(redis_client)
        if not agents:
            log.info("tier %s: no admitted agents yet, skipping", tier_name)
            return {"tier": tier_name, "agents": 0, "ingestors": []}

        ingestors = [cls(settings) for cls in ingestor_classes if not cls.needs_database]

        async def run_one(ing: Ingestor) -> dict[str, Any]:
            # Isolate failures: one ingestor raising must not cancel
            # its siblings.
            try:
                return {"ingestor": ing.name, **await ing.collect(agents, redis_client)}
            except Exception:  # noqa: BLE001
                log.exception("ingestor %s failed", ing.name)
                return {"ingestor": ing.name, "error": True}

        try:
            results = list(await asyncio.gather(*(run_one(ing) for ing in ingestors)))
        finally:
            for ing in ingestors:
                await ing.aclose()
        log.info("tier %s tick done: %d agents, %d ingestors", tier_name, len(agents), len(ingestors))
        return {
            "tier": tier_name,
            "agents": len(agents),
            "ingestors": results,
            "booked_for_window": direct,
        }
    finally:
        try:
            await redis_client.aclose()
        except Exception:  # noqa: BLE001
            pass


def build_schedulers(settings: Settings | None = None) -> dict[str, AsyncIOScheduler]:
    """One AsyncIOScheduler per tier. Caller is responsible for start/stop.

    Tiers listed in the comma-separated ``INGESTION_SKIP_TIERS`` env
    var are not scheduled here at all. In cloud deployments we skip
    ``slow`` so a host-driven systemd timer can run that tier as a
    one-shot — APScheduler's misfire-grace model is fine for the 5
    min and 1 h tiers but loses a daily run if the host sleeps past
    the grace window.
    """
    settings = settings or get_settings()
    schedulers: dict[str, AsyncIOScheduler] = {}

    skip = {
        s.strip().lower()
        for s in os.environ.get("INGESTION_SKIP_TIERS", "").split(",")
        if s.strip()
    }

    plan: tuple[tuple[str, list[type[Ingestor]], int], ...] = (
        (TierName.FAST, FAST, settings.fast_tier_seconds),
        (TierName.MEDIUM, MEDIUM, settings.medium_tier_seconds),
        (TierName.SLOW, SLOW, settings.slow_tier_seconds),
    )
    plan = tuple(p for p in plan if p[0] not in skip)
    if skip:
        log.info("scheduler: skipping tiers %s (driven externally)", sorted(skip))
    # First fire offsets stagger the tiers so they don't all start
    # collecting at once on startup. FAST runs ~10 s after boot, MEDIUM
    # ~30 s, SLOW ~60 s. After the first fire each tier ticks on its
    # own interval. Without an explicit next_run_time, APScheduler
    # waits a full interval before the first run — that's why a
    # 5-minute FAST tier still wouldn't have ticked an hour later.
    first_fire_offsets = {
        TierName.FAST: 10,
        TierName.MEDIUM: 30,
        TierName.SLOW: 60,
    }
    now = datetime.now(UTC)
    for tier_name, classes, interval in plan:
        sched = AsyncIOScheduler(
            job_defaults={
                "coalesce": True,        # squash backlog if we fall behind
                "max_instances": 1,      # never let two ticks of one tier overlap
                "misfire_grace_time": max(30, interval // 2),
            },
        )
        sched.add_job(
            run_tier,
            IntervalTrigger(seconds=interval),
            args=[settings, tier_name, classes],
            id=f"tier-{tier_name}",
            next_run_time=now + timedelta(seconds=first_fire_offsets[tier_name]),
        )
        schedulers[tier_name] = sched
    return schedulers
