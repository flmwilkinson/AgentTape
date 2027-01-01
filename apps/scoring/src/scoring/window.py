"""The hourly database window.

Neon charges while it is awake and sleeps after five quiet minutes, so
all database work happens in one short session an hour. Scoring leads:

1. ingestion saves its queued readings, discovery its candidates
2. scoring recomputes, and runs the weekly / daily jobs when due
3. the snapshotter builds the data the website reads
4. the website is told to refresh its pages

The other services take part through Redis: this end pushes a command
to ``window:cmd:<service>`` and waits for ``window:ack:<id>:<service>``.
A service that is down, slow or failing is logged and skipped, so one
broken part never blocks the rest. Between windows nothing here, or in
the API, touches the database.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import redis.asyncio as redis_async
from sqlalchemy import text

from scoring import budget
from scoring.compute import all_admitted_agent_ids, recompute_agents
from scoring.config import Settings, get_settings
from scoring.db import session_factory
from scoring.indexes import ensure_indexes, rebalance_all, snapshot_all_indexes
from scoring.retention import run_retention

log = logging.getLogger(__name__)

LAST_RESULT_KEY = "window:last"
ACK_GRACE_SECONDS = 5
RETENTION_KEY = "job:retention:last_day"
RETENTION_HOUR = 4
REBALANCE_HOUR = 3


async def ask(
    redis_client: Any, window_id: str, service: str, timeout_s: float, **payload: Any
) -> dict[str, Any]:
    """Have another service do its part. Never raises for its failures."""
    if not await redis_client.exists(f"window:worker:{service}"):
        log.warning("window %s: %s is not running, skipped", window_id, service)
        return {"ok": False, "error": "not running"}
    command = {"id": window_id, "deadline": time.time() + timeout_s, **payload}
    await redis_client.rpush(f"window:cmd:{service}", json.dumps(command))
    # Short waits in a loop: one long one would run into the Redis
    # client's own read timeout.
    ack = None
    while ack is None and time.time() < command["deadline"] + ACK_GRACE_SECONDS:
        ack = await redis_client.blpop([f"window:ack:{window_id}:{service}"], timeout=2)
    if ack is None:
        log.warning("window %s: %s timed out", window_id, service)
        return {"ok": False, "error": "timed out"}
    result: dict[str, Any] = json.loads(ack[1])
    if not result.get("ok"):
        log.warning("window %s: %s failed: %s", window_id, service, result.get("error"))
    return result


def last_rebalance_slot(now: datetime) -> datetime:
    """The most recent Monday 03:00 UTC."""
    monday = (now - timedelta(days=now.weekday())).replace(
        hour=REBALANCE_HOUR, minute=0, second=0, microsecond=0
    )
    return monday if monday <= now else monday - timedelta(days=7)


def rebalance_due(last_run: datetime | None, now: datetime) -> bool:
    """Due once per Monday slot. A slot missed (outage, slow mode) is
    caught up in the next window; a database that has never been
    rebalanced waits for a Monday, when it has scores to rank."""
    if last_run is None:
        return now.weekday() == 0 and now.hour >= REBALANCE_HOUR
    return last_run < last_rebalance_slot(now)


def retention_due(last_day: str | None, now: datetime) -> bool:
    return now.hour >= RETENTION_HOUR and last_day != f"{now:%Y-%m-%d}"


async def _wait_for_database(timeout_s: float) -> None:
    """Wake the database. A cold start takes a second or so."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            async with session_factory()() as session:
                await session.execute(text("SELECT 1"))
            return
        except Exception:
            if time.monotonic() >= deadline:
                raise
            await asyncio.sleep(3)


async def _notify_site(settings: Settings) -> bool:
    if not settings.site_revalidate_url or not settings.site_revalidate_secret:
        return False
    async with httpx.AsyncClient(timeout=15.0) as http:
        r = await http.post(
            settings.site_revalidate_url,
            headers={"Authorization": f"Bearer {settings.site_revalidate_secret}"},
        )
        r.raise_for_status()
    return True


async def run_window(
    redis_client: Any, settings: Settings | None = None, *, force: bool = False
) -> dict[str, Any]:
    settings = settings or get_settings()
    status = await budget.read_status(redis_client, settings)
    if status.decision != "run" and not force:
        log.warning("window skipped (%s): %s", status.decision, status.as_dict())
        return {"skipped": status.decision, "budget": status.as_dict()}

    window_id = uuid.uuid4().hex[:12]
    started = time.time()
    steps: dict[str, Any] = {}
    seconds: dict[str, float] = {}

    async def step(name: str, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run one step. A failure is recorded and the window carries on."""
        t0 = time.monotonic()
        try:
            steps[name] = await work()
        except Exception as e:  # noqa: BLE001
            log.exception("window %s: %s failed", window_id, name)
            steps[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
        seconds[name] = round(time.monotonic() - t0, 1)
        return steps[name]

    try:
        await _wait_for_database(settings.window_connect_seconds)
    except Exception as e:  # noqa: BLE001
        # Suspended (spending limit) or unreachable. Nothing is lost:
        # readings stay queued and the site keeps its last snapshot.
        log.error("window %s: database unavailable: %s", window_id, e)
        result = {
            "id": window_id,
            "ok": False,
            "at": datetime.now(UTC).isoformat(),
            "error": f"database unavailable: {type(e).__name__}",
        }
        await redis_client.set(LAST_RESULT_KEY, json.dumps(result))
        return result

    async def recompute() -> dict[str, int]:
        async with session_factory()() as session:
            await ensure_indexes(session)
            ids = await all_admitted_agent_ids(session)
            return await recompute_agents(session, ids, redis_client, settings)

    async def indexes() -> dict[str, Any]:
        async with session_factory()() as session:
            last_run = (
                await session.execute(text("SELECT max(run_at) FROM rebalances"))
            ).scalar_one_or_none()
            rebalanced = rebalance_due(last_run, datetime.now(UTC))
            if rebalanced:
                await rebalance_all(session, redis_client)
            await snapshot_all_indexes(session)
        return {"rebalanced": rebalanced}

    async def retention() -> dict[str, Any]:
        now = datetime.now(UTC)
        if not retention_due(await redis_client.get(RETENTION_KEY), now):
            return {"ran": False}
        affected = await run_retention()
        await redis_client.set(RETENTION_KEY, f"{now:%Y-%m-%d}")
        async with session_factory()() as session:
            size: int = (
                await session.execute(text("SELECT pg_database_size(current_database())"))
            ).scalar_one()
        await redis_client.set(budget.STORAGE_KEY, int(size))
        return {"ran": True, **affected}

    try:
        limit = settings.window_step_seconds
        await asyncio.gather(
            step("ingestion", lambda: ask(redis_client, window_id, "ingestion", limit)),
            step("discovery", lambda: ask(redis_client, window_id, "discovery", limit)),
        )
        await step("scoring", recompute)
        await step("indexes", indexes)
        cleaned = await step("retention", retention)
        # Once a day the snapshotter rereads everything, which picks up
        # rows that were deleted or corrected.
        snapshot = await step(
            "snapshot",
            lambda: ask(
                redis_client, window_id, "snapshot", limit, full=bool(cleaned.get("ran"))
            ),
        )
    finally:
        ended = time.time()
        await budget.record_window(redis_client, settings, started=started, ended=ended)

    if snapshot.get("ok"):
        await step("site", lambda: _notify_site(settings))
    result = {
        "id": window_id,
        "ok": all(
            not (isinstance(s, dict) and s.get("ok") is False) for s in steps.values()
        ),
        "at": datetime.fromtimestamp(started, UTC).isoformat(),
        "seconds": round(ended - started, 1),
        "step_seconds": seconds,
        "steps": steps,
        "budget": (await budget.read_status(redis_client, settings)).as_dict(),
    }
    await redis_client.set(LAST_RESULT_KEY, json.dumps(result, default=str))
    log.info("window %s done in %.0fs: %s", window_id, ended - started, seconds)
    return result


async def run_window_job() -> None:
    """Scheduler entry point."""
    settings = get_settings()
    client = redis_async.from_url(settings.redis_url, decode_responses=True)
    try:
        await run_window(client, settings)
    except Exception:  # noqa: BLE001
        log.exception("window failed")
    finally:
        await client.aclose()


async def seconds_until_first_window(settings: Settings) -> float:
    """Restarts keep the hourly rhythm instead of adding a window each."""
    client = redis_async.from_url(settings.redis_url, decode_responses=True)
    try:
        last = await client.get(budget.LAST_KEY)
    except Exception:  # noqa: BLE001
        last = None
    finally:
        await client.aclose()
    boot_delay = 60.0  # let the other services come up
    if not last:
        return boot_delay
    return max(boot_delay, float(last) + settings.window_interval_seconds - time.time())
