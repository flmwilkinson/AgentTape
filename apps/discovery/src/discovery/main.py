"""Long-running discovery service.

Hosts /health and runs each scout on its own APScheduler job. What the
scouts find waits in Redis until the next database update, when
``discovery.cycle`` stores it and runs the promoter. The CLI
(``python -m discovery.run``) is the same code path used for one-off
invocations and tests.

Set ``DISCOVERY_SCHEDULER=off`` to disable the scheduler (useful when
running just the FastAPI part for local dev).
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import Any

import redis.asyncio as redis_async
from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.interval import IntervalTrigger  # type: ignore[import-untyped]
from fastapi import FastAPI, HTTPException

from discovery import cycle
from discovery.config import get_settings
from discovery.scouts import ALL_SCOUTS, Scout
from discovery.telemetry import init as init_telemetry
from discovery.vet import vet

init_telemetry("agenttape-discovery")

log = logging.getLogger(__name__)


async def _run_scout_job(scout_cls: type[Scout], redis_client: Any) -> None:
    settings = get_settings()
    scout = scout_cls(settings)
    seen = kept = 0
    try:
        async for batch in scout.batches():
            keep = await vet(redis_client, scout._http, settings, batch)
            await cycle.add_candidates(redis_client, keep)
            seen, kept = seen + len(batch), kept + len(keep)
        log.info("scout %s saw %d, %d to list", scout_cls.name, seen, kept)
    except Exception:  # noqa: BLE001
        log.exception("scout %s failed", scout_cls.name)
    finally:
        await scout.aclose()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    scheduler: AsyncIOScheduler | None = None
    task: asyncio.Task[None] | None = None
    redis_client: Any = None
    if os.environ.get("DISCOVERY_SCHEDULER", "on").lower() != "off":
        redis_client = redis_async.from_url(get_settings().redis_url, decode_responses=True)
        task = asyncio.create_task(cycle.run_forever(redis_client))
        scheduler = AsyncIOScheduler()
        # APScheduler bug fix: passing ``next_run_time=None`` to
        # ``add_job`` PAUSES the job indefinitely; the comment that
        # used to live here ("stagger first run by 30s") was wrong.
        # The IntervalTrigger then has nothing to compute from and the
        # scout never fires. Symptom in production was no admissions
        # since cloud bootstrap. Now we set an explicit first-run
        # 30 seconds after boot, staggered 15s per scout so we don't
        # slam every external API at the same instant.
        first_run_base = datetime.now(UTC) + timedelta(seconds=30)
        for idx, cls in enumerate(ALL_SCOUTS):
            scheduler.add_job(
                _run_scout_job,
                IntervalTrigger(seconds=cls.interval_seconds),
                args=[cls, redis_client],
                id=f"scout-{cls.name}",
                next_run_time=first_run_base + timedelta(seconds=idx * 15),
            )
        scheduler.start()
        scheduled = scheduler.get_jobs()
        log.info(
            "discovery scheduler started with %d jobs; first scout fires at %s",
            len(scheduled),
            first_run_base.isoformat(),
        )
    yield
    if scheduler is not None:
        scheduler.shutdown(wait=False)
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await redis_client.aclose()


app = FastAPI(title="AgentTape Discovery", version="0.0.0", lifespan=lifespan)


@app.get("/health")
@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "discovery"}


@app.get("/ready")
async def ready() -> dict[str, Any]:
    """Redis, and when candidates were last reviewed.

    Never queries the database: anything that polled this would keep Neon
    awake, and billed, around the clock.
    """
    client = redis_async.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        promoted = await client.get("cycle:promoted")
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"redis: {e}") from e
    finally:
        await client.aclose()
    return {"status": "ready", "last_promoted": promoted}
