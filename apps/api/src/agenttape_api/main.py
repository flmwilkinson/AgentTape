from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy import text

from agenttape_api.db.session import session_factory
from agenttape_api.rate_limit import limiter, public_rate_limit
from agenttape_api.reader import sql_fallback
from agenttape_api.routes import ROUTERS
from agenttape_api.snapshot.model import current_reader, keep_fresh, refresh_once
from agenttape_api.telemetry import init as init_telemetry

# Boot telemetry as soon as the module is imported — uvicorn imports
# main.py before opening the socket, so traces cover the first request.
init_telemetry("agenttape-api")

log = logging.getLogger(__name__)



@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Keep the newest snapshot in memory (see ``agenttape_api.snapshot``)."""
    client = redis_async.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"))
    try:
        await refresh_once(client)
    except Exception as e:  # noqa: BLE001
        log.warning("no snapshot at startup: %s", e)
    task = asyncio.create_task(keep_fresh(client))
    yield
    task.cancel()
    await client.aclose()


app = FastAPI(
    title="AgentTape API",
    version="0.0.0",
    lifespan=lifespan,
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


# Data changes once an hour, so let browsers and any CDN in front hold
# replies briefly. Not for errors, and not for the operational pages.
CACHE_CONTROL = "public, max-age=60, s-maxage=300, stale-while-revalidate=3600"
UNCACHED = ("/admin", "/health", "/ready")


@app.middleware("http")
async def cache_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    if (
        request.method == "GET"
        and response.status_code == 200
        and not request.url.path.startswith(UNCACHED)
    ):
        response.headers.setdefault("Cache-Control", CACHE_CONTROL)
    return response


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
    """Whether the API can answer with data. With a snapshot loaded that
    needs no database, and a probe must not wake it: it bills by the
    minute awake."""
    reader = current_reader()
    if reader is not None:
        return {"status": "ready", "source": "snapshot", "built_at": reader.snapshot.built_at}
    if not sql_fallback():
        raise HTTPException(
            status_code=503, detail={"status": "not_ready", "reason": "no snapshot yet"}
        )
    try:
        async with session_factory()() as session:
            await session.execute(text("SELECT 1"))
    except Exception as e:
        raise HTTPException(
            status_code=503, detail={"status": "not_ready", "db_error": str(e)}
        ) from e
    return {"status": "ready", "source": "database"}
