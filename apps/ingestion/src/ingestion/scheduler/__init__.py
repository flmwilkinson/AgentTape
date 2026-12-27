"""One APScheduler instance per collection tier, and one for updates.

Why separate schedulers and not one with several jobs:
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

from ingestion import buffer
from ingestion.config import Settings, get_settings
from ingestion.db import session_factory
from ingestion.sources.base import Ingestor, open_redis
from ingestion.tiers import TIERS, TierName
from ingestion.update import tick

log = logging.getLogger(__name__)


async def collect(settings: Settings, tier_name: str) -> dict[str, Any]:
    """Collect one tier and leave the readings for the next update.

    Doesn't touch the database, so it can run as often as the sources
    allow. The few sources that also write benchmark results do so
    themselves; they are all in the daily tier.
    """
    redis_client = await open_redis(settings)
    try:
        agents = await buffer.saved_agents(redis_client)
        if not agents:
            log.info("tier %s: no agent list yet, skipping", tier_name)
            return {"tier": tier_name, "agents": 0, "ingestors": []}

        async def run_one(ing: Ingestor) -> dict[str, Any]:
            # One source failing must not stop the others.
            try:
                if type(ing).run is not Ingestor.run:
                    async with session_factory()() as session:
                        return {
                            "ingestor": ing.name,
                            **await ing.run(session, agents, redis_client),
                        }
                readings = await ing.fetch(agents)
                await buffer.add_readings(redis_client, readings)
            except Exception:  # noqa: BLE001
                log.exception("ingestor %s failed", ing.name)
                return {"ingestor": ing.name, "error": True}
            return {"ingestor": ing.name, "fetched": len(readings)}

        ingestors = [cls(settings) for cls in TIERS[tier_name]]
        try:
            results = list(await asyncio.gather(*(run_one(ing) for ing in ingestors)))
        finally:
            for ing in ingestors:
                await ing.aclose()
        log.info("tier %s collected: %s", tier_name, results)
        return {"tier": tier_name, "agents": len(agents), "ingestors": results}
    finally:
        await redis_client.aclose()


async def _tick_job(settings: Settings) -> None:
    try:
        await tick(settings)
    except Exception:  # noqa: BLE001
        log.exception("update failed; the readings are kept for the next one")


def build_schedulers(settings: Settings | None = None) -> dict[str, AsyncIOScheduler]:
    """One AsyncIOScheduler per tier. Caller is responsible for start/stop.

    Tiers listed in the comma-separated ``INGESTION_SKIP_TIERS`` env
    var are not scheduled here at all. In cloud deployments we skip
    ``slow`` so a host-driven systemd timer can run that tier as a
    one-shot — APScheduler's misfire-grace model is fine for the
    frequent tiers but loses a daily run if the host sleeps past
    the grace window.
    """
    settings = settings or get_settings()
    schedulers: dict[str, AsyncIOScheduler] = {}

    skip = {
        s.strip().lower()
        for s in os.environ.get("INGESTION_SKIP_TIERS", "").split(",")
        if s.strip()
    }

    plan: tuple[tuple[str, int], ...] = (
        (TierName.FAST, settings.fast_tier_seconds),
        (TierName.MENTIONS, settings.mentions_tier_seconds),
        (TierName.MEDIUM, settings.medium_tier_seconds),
        (TierName.SLOW, settings.slow_tier_seconds),
    )
    plan = tuple(p for p in plan if p[0] not in skip)
    if skip:
        log.info("scheduler: skipping tiers %s (driven externally)", sorted(skip))
    # Without an explicit first run APScheduler waits a full interval.
    # The first update goes ahead of the tiers: it saves the agent list
    # they work from.
    first_fire_offsets = {
        TierName.FAST: 60,
        TierName.MENTIONS: 75,
        TierName.MEDIUM: 90,
        TierName.SLOW: 120,
    }
    now = datetime.now(UTC)
    for tier_name, interval in plan:
        sched = AsyncIOScheduler(
            job_defaults={
                "coalesce": True,        # squash backlog if we fall behind
                "max_instances": 1,      # never let two ticks of one tier overlap
                "misfire_grace_time": max(30, interval // 2),
            },
        )
        sched.add_job(
            collect,
            IntervalTrigger(seconds=interval),
            args=[settings, tier_name],
            id=f"tier-{tier_name}",
            next_run_time=now + timedelta(seconds=first_fire_offsets[tier_name]),
        )
        schedulers[tier_name] = sched

    clock = AsyncIOScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    clock.add_job(
        _tick_job, IntervalTrigger(seconds=10), args=[settings], id="update", next_run_time=now
    )
    schedulers["update"] = clock
    return schedulers
