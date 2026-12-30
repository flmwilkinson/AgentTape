"""This service's end of the hourly database window.

Scoring leads the window (see ``scoring.window``) and hands each service
its turn through Redis. The same file is used by ingestion, discovery
and the API's snapshotter; keep the copies identical.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import redis.asyncio as redis_async

log = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 20
ACK_TTL_SECONDS = 3600

Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


async def _heartbeat(client: Any, service: str) -> None:
    """Tell scoring this service is up, also while it is mid-turn."""
    while True:
        try:
            await client.set(f"window:worker:{service}", "1", ex=HEARTBEAT_SECONDS * 3)
        except Exception as e:  # noqa: BLE001
            log.warning("window heartbeat failed: %s", e)
        await asyncio.sleep(HEARTBEAT_SECONDS)


async def handle(client: Any, service: str, command: dict[str, Any], handler: Handler) -> None:
    """Run one turn and report back."""
    remaining = float(command["deadline"]) - time.time()
    if remaining <= 0:
        log.info("window %s: too late, ignored", command["id"])
        return
    try:
        result = {"ok": True, **await asyncio.wait_for(handler(command), timeout=remaining)}
    except Exception as e:  # noqa: BLE001
        log.exception("window %s: %s failed", command["id"], service)
        result = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
    key = f"window:ack:{command['id']}:{service}"
    await client.rpush(key, json.dumps(result, default=str))
    await client.expire(key, ACK_TTL_SECONDS)


async def serve(redis_url: str, service: str, handler: Handler) -> None:
    """Wait for turns, forever. Survives Redis restarts."""
    client: Any = redis_async.from_url(redis_url, decode_responses=True)
    beat = asyncio.create_task(_heartbeat(client, service))
    log.info("window worker %s ready", service)
    try:
        while True:
            try:
                item = await client.blpop([f"window:cmd:{service}"], timeout=2)
                if item is not None:
                    await handle(client, service, json.loads(item[1]), handler)
            except Exception as e:  # noqa: BLE001
                log.warning("window worker %s: %s", service, e)
                await asyncio.sleep(5)
    finally:
        beat.cancel()
        await client.aclose()
