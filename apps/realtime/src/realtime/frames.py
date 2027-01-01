"""The first frame of each connection.

Read from what the snapshotter leaves in Redis each hour, so a visitor
opening a page never wakes the database. Before the first build (a new
install, local development) it falls back to SQL, except in production
(READ_FALLBACK_SQL=off), where visitors must never wake the database.
"""
from __future__ import annotations

import json
import os
from typing import Any

import redis.asyncio as redis_async

from realtime import snapshots
from realtime.db import session_factory

# Written by agenttape_api.snapshot.build.
EVENTS = "rm:rt:events"
AGENTS = "rm:rt:agents"
INDEXES = "rm:rt:indexes"

_client: Any = None


def _redis() -> Any:
    global _client
    if _client is None:
        _client = redis_async.from_url(
            os.environ.get("REDIS_URL", "redis://redis:6379/0"), decode_responses=True
        )
    return _client


def _sql_fallback() -> bool:
    return os.environ.get("READ_FALLBACK_SQL", "on").lower() != "off"


async def ticker() -> dict[str, Any]:
    raw = await _redis().get(EVENTS)
    if raw is None:
        if not _sql_fallback():
            return {"type": "snapshot", "scope": "ticker", "events": []}
        async with session_factory()() as session:
            return await snapshots.ticker_snapshot(session)
    return {"type": "snapshot", "scope": "ticker", "events": json.loads(raw)}


async def agent(slug: str) -> dict[str, Any] | None:
    raw, built = await _redis().hget(AGENTS, slug), await _redis().exists(EVENTS)
    if raw is None:
        if built or not _sql_fallback():
            return None
        async with session_factory()() as session:
            return await snapshots.agent_snapshot(session, slug)
    return {"type": "snapshot", "scope": "agent", **json.loads(raw)}


async def index(slug: str) -> dict[str, Any] | None:
    raw, built = await _redis().hget(INDEXES, slug), await _redis().exists(EVENTS)
    if raw is None:
        if built or not _sql_fallback():
            return None
        async with session_factory()() as session:
            return await snapshots.index_snapshot(session, slug)
    return {"type": "snapshot", "scope": "index", **json.loads(raw)}


async def watchlist(slugs: list[str]) -> dict[str, Any]:
    if slugs and _sql_fallback() and not await _redis().exists(EVENTS):
        async with session_factory()() as session:
            return await snapshots.watchlist_snapshot(session, slugs)
    found = await _redis().hmget(AGENTS, slugs) if slugs else []
    agents = []
    for raw in found:
        if raw is None:
            continue
        a = json.loads(raw)
        header = {k: a["agent"][k] for k in ("slug", "name", "description", "discovered_at")}
        agents.append({**header, "score": a["score"]})
    return {"type": "snapshot", "scope": "watchlist", "agents": agents}
