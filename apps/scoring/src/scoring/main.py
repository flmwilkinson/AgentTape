"""FastAPI app for the scoring service container.

The container runs ``uvicorn scoring.main:app``. The lifespan hook starts
the scheduler for the hourly database window (``scoring.window``). It
does not touch the database itself, so the service starts even when the
database is suspended.

Set ``SCORING_RUNNERS=off`` to start /health-only.
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException

from scoring.config import get_settings
from scoring.scheduler import build_scheduler
from scoring.telemetry import init as init_telemetry
from scoring.window import LAST_RESULT_KEY, seconds_until_first_window

init_telemetry("agenttape-scoring")

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    scheduler = None
    if os.environ.get("SCORING_RUNNERS", "on").lower() != "off":
        settings = get_settings()
        delay = await seconds_until_first_window(settings)
        scheduler = build_scheduler(settings, first_in_seconds=delay)
        scheduler.start()
        log.info("scoring: first window in %.0fs", delay)

    yield

    if scheduler is not None:
        scheduler.shutdown(wait=False)


app = FastAPI(title="AgentTape Scoring", version="0.0.0", lifespan=lifespan)


@app.get("/health")
@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "scoring"}


@app.get("/ready")
async def ready() -> dict[str, Any]:
    """Redis ping plus how the last window went. Deliberately doesn't
    query the database: a probe would keep it awake, and billed."""
    client = redis_async.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        last = await client.get(LAST_RESULT_KEY)
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail={"status": "not_ready", "redis": False, "redis_error": str(e)},
        ) from e
    finally:
        await client.aclose()
    return {"status": "ready", "redis": True, "last_window": json.loads(last) if last else None}
