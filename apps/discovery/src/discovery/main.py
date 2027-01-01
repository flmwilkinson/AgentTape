"""Long-running discovery service.

Hosts /health and runs each scout on its own APScheduler job. What the
scouts find is judged (``discovery.vet``) and queued in Redis; the hourly
database window stores the queue and runs the promoter
(``discovery.window``). The CLI (``python -m discovery.run``) uses the
same code for one-off runs.

Set ``DISCOVERY_SCHEDULER=off`` to disable the scheduler (useful when
running just the FastAPI part for local dev).
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import redis.asyncio as redis_async
from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.interval import IntervalTrigger  # type: ignore[import-untyped]
from fastapi import FastAPI, HTTPException

from discovery.config import get_settings
from discovery.scouts import ALL_SCOUTS, Scout
from discovery.scouts.base import queue_candidates
from discovery.sites import find_sites
from discovery.telemetry import init as init_telemetry
from discovery.vet import vet
from discovery.window import handle_window
from discovery.window_worker import serve

init_telemetry("agenttape-discovery")

log = logging.getLogger(__name__)


async def _run_scout_job(scout_cls: type[Scout]) -> None:
    settings = get_settings()
    scout = scout_cls(settings)
    client = redis_async.from_url(settings.redis_url, decode_responses=True)
    try:
        seen = kept = 0
        async for batch in scout.batches():
            keep = await vet(client, scout._http, settings, batch)
            await queue_candidates(client, keep)
            seen, kept = seen + len(batch), kept + len(keep)
        log.info("scout %s saw %d, %d to list", scout_cls.name, seen, kept)
    except Exception:  # noqa: BLE001
        log.exception("scout %s failed", scout_cls.name)
    finally:
        await scout.aclose()
        await client.aclose()


async def _run_sites_job() -> None:
    """Closed-source agents, from popular websites. Once a day."""
    settings = get_settings()
    client = redis_async.from_url(settings.redis_url, decode_responses=True)
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": settings.user_agent},
            timeout=httpx.Timeout(12.0, connect=6.0),
            follow_redirects=True,
        ) as http:
            await find_sites(client, http, settings)
    except Exception:  # noqa: BLE001
        log.exception("sites job failed")
    finally:
        await client.aclose()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    scheduler: AsyncIOScheduler | None = None
    worker: asyncio.Task[None] | None = None
    if os.environ.get("DISCOVERY_SCHEDULER", "on").lower() != "off":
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
                args=[cls],
                id=f"scout-{cls.name}",
                next_run_time=first_run_base + timedelta(seconds=idx * 15),
            )
        scheduler.add_job(
            _run_sites_job,
            IntervalTrigger(hours=24),
            id="sites",
            next_run_time=first_run_base + timedelta(minutes=5),
        )
        scheduler.start()
        scheduled = scheduler.get_jobs()
        log.info(
            "discovery scheduler started with %d jobs; first scout fires at %s",
            len(scheduled),
            first_run_base.isoformat(),
        )
        worker = asyncio.create_task(
            serve(get_settings().redis_url, "discovery", handle_window)
        )
    yield
    if worker is not None:
        worker.cancel()
    if scheduler is not None:
        scheduler.shutdown(wait=False)


app = FastAPI(title="AgentTape Discovery", version="0.0.0", lifespan=lifespan)


@app.get("/health")
@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "discovery"}


@app.get("/ready")
async def ready() -> dict[str, Any]:
    """Redis ping. Deliberately doesn't query the database: a probe
    would keep it awake, and billed."""
    client: Any = redis_async.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        # redis-py types ping() as ``Awaitable[bool] | bool``; the asyncio
        # client always returns the awaitable.
        await client.ping()
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail={"status": "not_ready", "redis": False, "redis_error": str(e)},
        ) from e
    finally:
        await client.aclose()
    return {"status": "ready", "redis": True}
