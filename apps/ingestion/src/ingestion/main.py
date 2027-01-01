"""FastAPI app for the ingestion service container.

The container runs ``uvicorn ingestion.main:app``; the lifespan hook
starts the three-tier scheduler in-process. Set
``INGESTION_SCHEDULER=off`` to launch /health-only (useful for quickly
iterating on the API without the schedulers eating CPU).
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException

from ingestion.config import get_settings
from ingestion.scheduler import build_schedulers
from ingestion.telemetry import init as init_telemetry
from ingestion.window import handle_window
from ingestion.window_worker import serve

init_telemetry("agenttape-ingestion")

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    schedulers: dict[str, Any] = {}
    worker: asyncio.Task[None] | None = None
    if os.environ.get("INGESTION_SCHEDULER", "on").lower() != "off":
        schedulers = build_schedulers(get_settings())
        for sched in schedulers.values():
            sched.start()
        worker = asyncio.create_task(
            serve(get_settings().redis_url, "ingestion", handle_window)
        )
        log.info("ingestion schedulers started: %s", list(schedulers))
    yield
    if worker is not None:
        worker.cancel()
    for sched in schedulers.values():
        sched.shutdown(wait=False)


app = FastAPI(title="AgentTape Ingestion", version="0.0.0", lifespan=lifespan)


@app.get("/health")
@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "ingestion"}


@app.get("/ready")
async def ready() -> dict[str, Any]:
    """Redis ping. Deliberately doesn't query the database: a probe
    would keep it awake, and billed."""
    client = redis_async.from_url(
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
