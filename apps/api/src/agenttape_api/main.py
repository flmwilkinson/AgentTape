from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any

import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from agenttape_api import saved
from agenttape_api.db.session import session_factory
from agenttape_api.rate_limit import limiter, public_rate_limit
from agenttape_api.routes import ROUTERS
from agenttape_api.telemetry import init as init_telemetry

# Boot telemetry as soon as the module is imported — uvicorn imports
# main.py before opening the socket, so traces cover the first request.
init_telemetry("agenttape-api")

log = logging.getLogger(__name__)

REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Requests are answered from the saved copy, never from the database.
    store = redis_async.from_url(REDIS_URL)
    task = asyncio.create_task(saved.run_forever(store, session_factory()))
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    await store.aclose()


app = FastAPI(
    lifespan=lifespan,
    title="AgentTape API",
    version="0.0.0",
    description=(
        "Read API for the AgentTape live AI-agent index. Every score on the "
        "wire is an envelope — headline + four pillars + manipulation_resistance. "
        "There is no headline-only path."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*", "x-api-key"],
)

# Rate limiting: 60 rpm anon / 600 rpm with X-API-Key. The middleware
# applies the limit to every route; routes that need stricter limits
# can decorate themselves with @limiter.limit(...).
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]
app.add_middleware(SlowAPIMiddleware)


@app.middleware("http")
async def attach_rate_limit(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    # slowapi looks for ``request.state.view_rate_limit`` (a string like
    # "60/minute") to decide which bucket to count against. Setting it
    # per-request lets us key auth vs anon off the X-API-Key header.
    request.state.view_rate_limit = public_rate_limit(request)
    return await call_next(request)


for router in ROUTERS:
    app.include_router(router)


@app.get("/", tags=["meta"])
async def root() -> dict[str, str]:
    return {"service": "agenttape-api", "docs": "/docs"}


@app.get("/health", tags=["meta"])
@app.get("/healthz", tags=["meta"])
async def health() -> dict[str, str]:
    """Liveness probe — the process is alive. Always returns 200 if reachable."""
    return {"status": "ok", "service": "api"}


@app.get("/ready", tags=["meta"])
async def ready() -> dict[str, Any]:
    """Redis answers and there is a copy of the site to serve.

    Never queries the database: anything that polled this would keep Neon
    awake, and billed, around the clock.
    """
    store = redis_async.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    try:
        await store.ping()
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"redis: {e}") from e
    finally:
        await store.aclose()
    copy = saved.site()
    return {"status": "ready", "updated_at": copy.at.isoformat() if copy else None}


@app.get("/status", tags=["meta"])
async def status() -> dict[str, Any]:
    """When the site last changed and when it will next."""
    copy = saved.site()
    if copy is None:
        return {"updated_at": None, "next_update_at": None, "every_minutes": None}
    store = redis_async.from_url(
        REDIS_URL, decode_responses=True, socket_connect_timeout=2, socket_timeout=2
    )
    next_at = minutes = None
    try:
        next_at, minutes = await store.get("cycle:next"), await store.get("cycle:minutes")
    except redis_async.RedisError:
        log.warning("status: redis didn't answer")
    finally:
        await store.aclose()
    return {
        "updated_at": copy.at.isoformat(),
        "next_update_at": next_at,
        "every_minutes": int(minutes) if minutes else None,
    }
