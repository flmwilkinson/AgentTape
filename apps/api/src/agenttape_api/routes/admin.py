"""/admin status page.

HTTP Basic auth gated. Returns the operational view of the system —
the page the on-call engineer pulls up first when something looks off.

Auth: ``ADMIN_USER`` / ``ADMIN_PASSWORD`` env vars. If unset, the page
is disabled and returns 503; we fail-closed because a public /admin
would be a great target for scraping.

Metrics:
    - admitted_agents      count of agents.eligibility_status='admitted'
    - candidates_pending   count of discovery_candidates rows still in
                           the "pending review" grey zone
    - last_signal_per_source  most recent signal captured_at per source
                              (proxy for "last successful ingestor run")
    - last_rebalance_per_index  per-index latest run_at
    - ws_connections       fetched from realtime's /admin/stats
    - redis_lag_ms         server-side ping latency
    - window               how the last database window went, with the
                           month's database cost against the budget
    - readings_queued      readings waiting for the next window
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
import redis.asyncio as redis_async
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from agenttape_api.reader import ReaderDep

router = APIRouter(prefix="/admin", tags=["admin"])
security = HTTPBasic()


def _check_basic(creds: Annotated[HTTPBasicCredentials, Depends(security)]) -> None:
    user = os.environ.get("ADMIN_USER")
    pw = os.environ.get("ADMIN_PASSWORD")
    if not user or not pw:
        raise HTTPException(
            status_code=503,
            detail="admin disabled — set ADMIN_USER / ADMIN_PASSWORD",
        )
    # Constant-time compares so we don't leak the user/password length.
    ok_user = secrets.compare_digest(creds.username.encode(), user.encode())
    ok_pw = secrets.compare_digest(creds.password.encode(), pw.encode())
    if not (ok_user and ok_pw):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="bad credentials",
            headers={"WWW-Authenticate": "Basic"},
        )


@router.get("/status")
async def status_page(
    _: Annotated[None, Depends(_check_basic)], reader: ReaderDep
) -> dict[str, Any]:
    from_db = await reader.admin_status()
    ws, redis_lag, window = await asyncio.gather(
        _ws_connections(), _redis_ping_ms(), window_status()
    )
    return {**from_db, "ws_connections": ws, "redis_lag_ms": redis_lag, **window}


async def window_status() -> dict[str, Any]:
    """How the last database window went, what the database has cost this
    month (an estimate, see ``scoring.budget``) and how much is queued."""
    try:
        client: Any = redis_async.from_url(
            os.environ.get("REDIS_URL", "redis://redis:6379/0"),
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        try:
            last = await client.get("window:last")
            queued = await client.xlen("q:signals")
            usage = await client.hgetall(f"budget:{datetime.now(UTC):%Y-%m}")
        finally:
            await client.aclose()
    except Exception as e:  # noqa: BLE001
        return {"window": {"error": str(e)}}
    return {
        "window": json.loads(last) if last else None,
        "readings_queued": queued,
        "database_awake_hours_this_month": round(float(usage.get("awake_seconds", 0)) / 3600, 2),
        "windows_this_month": int(usage.get("windows", 0)),
    }


# ---------------------------------------------------------------- probes


async def _ws_connections() -> dict[str, Any]:
    """Scrape the realtime service's /admin/stats endpoint."""
    base = os.environ.get("REALTIME_INTERNAL_URL", "http://realtime:8002")
    try:
        async with httpx.AsyncClient(timeout=2.0) as http:
            r = await http.get(f"{base}/admin/stats")
            r.raise_for_status()
            return r.json().get("connections") or {}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


async def _redis_ping_ms() -> float | None:
    url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    try:
        client: Any = redis_async.from_url(
            url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2
        )
        t0 = time.perf_counter()
        await client.ping()
        dt = (time.perf_counter() - t0) * 1000
        await client.aclose()
        return round(dt, 2)
    except Exception:  # noqa: BLE001
        return None
