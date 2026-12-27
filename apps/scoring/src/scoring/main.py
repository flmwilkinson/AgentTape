"""FastAPI app for the scoring service container.

The container runs ``uvicorn scoring.main:app``. The lifespan hook starts
``scoring.cycle``, which recomputes scores each time ingestion has written
new readings.

Set ``SCORING_RUNNERS=off`` to start /health only.
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException

from scoring.config import get_settings
from scoring.cycle import run_forever
from scoring.telemetry import init as init_telemetry

init_telemetry("agenttape-scoring")

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    task: asyncio.Task[None] | None = None
    redis_client: Any = None
    if os.environ.get("SCORING_RUNNERS", "on").lower() != "off":
        redis_client = redis_async.from_url(get_settings().redis_url, decode_responses=True)
        task = asyncio.create_task(run_forever(redis_client))
        log.info("scoring: waiting for updates")

    yield

    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await redis_client.aclose()


app = FastAPI(title="AgentTape Scoring", version="0.0.0", lifespan=lifespan)


@app.get("/health")
@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "scoring"}


@app.get("/ready")
async def ready() -> dict[str, Any]:
    """Redis, and when scores were last computed.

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
        scored = await client.get("cycle:scored")
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"redis: {e}") from e
    finally:
        await client.aclose()
    return {"status": "ready", "last_scored": scored}
