"""The queue between collecting readings and storing them.

Collectors run on their own schedule and never touch the database. A
changed reading goes on a Redis stream (and straight to the live
ticker); once an hour the database window moves the stream into
Postgres. An entry is removed only after its insert has committed, and
every row carries an id chosen when it was queued, so a crash or an
outage means rows are written late, never lost or doubled.

Keys:
    q:signals        stream of readings and spike events waiting to be stored
    signals:latest   hash "<agent>|<source>" -> last value seen, for deduping
    signals:seeded   day the hash was last rebuilt from the database
    cache:agents     the agents to collect for, refreshed every window
"""
from __future__ import annotations

import json
import logging
import time
import uuid
import zlib
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ingestion.sources.base import (
    NO_DATA,
    AgentRow,
    SignalReading,
    spike_payload,
    tick_messages,
)

log = logging.getLogger(__name__)

STREAM = "q:signals"
LATEST = "signals:latest"
SEEDED = "signals:seeded"
AGENTS = "cache:agents"
# About 3 weeks of a database outage at December 2026 volumes.
STREAM_MAX = 3_000_000
BATCH = 2000
# signals.value is numeric(30, 6).
VALUE_LIMIT = 1e24


def _field(agent_id: UUID | str, source: str) -> str:
    return f"{agent_id}|{source}"


# ------------------------------------------------------------- collecting


async def enqueue(
    redis_client: Any,
    readings: Sequence[SignalReading],
    slug_by_id: dict[UUID, str],
    *,
    spike_multiplier: float,
) -> dict[str, int]:
    """Queue the readings whose value changed, and announce them live."""
    stats = {"fetched": len(readings), "written": 0, "spiked": 0, "changed": 0, "deduped": 0}
    seeded = bool(await redis_client.exists(SEEDED))
    for i in range(0, len(readings), BATCH):
        chunk = readings[i : i + BATCH]
        known = await redis_client.hmget(
            LATEST, [_field(r.agent_id, r.source.value) for r in chunk]
        )
        latest: dict[str, float] = {
            _field(r.agent_id, r.source.value): float(v)
            for r, v in zip(chunk, known, strict=True)
            if v is not None
        }
        ticks: list[tuple[str, str]] = []
        updates: dict[str, str] = {}
        # One transaction: a reading is remembered as seen only if it
        # is also on the queue.
        pipe = redis_client.pipeline(transaction=True)
        for r in chunk:
            # Same precision as the signals table, so a value read back
            # from there compares equal.
            r.value = round(float(r.value), 6)
            key = _field(r.agent_id, r.source.value)
            prior = latest.get(key)
            if prior is not None and prior == r.value:
                stats["deduped"] += 1
                continue
            latest[key] = r.value
            updates[key] = repr(r.value)
            entry: dict[str, Any] = {
                "id": str(uuid.uuid4()),
                "a": str(r.agent_id),
                "s": r.source.value,
                "v": repr(r.value),
                "t": r.captured_at.isoformat(),
            }
            if prior is None and not seeded:
                # The memory of past values is gone (new or wiped
                # Redis), so this may be a repeat. ``flush`` checks.
                entry["check"] = "1"
            spike: dict[str, Any] | None = None
            if prior is not None:
                stats["changed"] += 1
                # prior > 0 avoids calling 0 -> 1 a spike.
                if prior > 0 and r.value >= prior * spike_multiplier:
                    spike = spike_payload(r, prior, slug_by_id.get(r.agent_id))
                    stats["spiked"] += 1
                    entry["spike"] = json.dumps(spike)
            pipe.xadd(STREAM, entry, maxlen=STREAM_MAX, approximate=True)
            stats["written"] += 1
            if "check" not in entry and r.value != NO_DATA:
                ticks += tick_messages(r, prior, slug_by_id.get(r.agent_id), spike)
        if updates:
            pipe.hset(LATEST, mapping=updates)
            await pipe.execute()
        await _announce(redis_client, ticks)
    return stats


async def unread_first(
    redis_client: Any, agents: Sequence[AgentRow], source: str
) -> list[AgentRow]:
    """The agents with no reading from ``source`` yet, then the rest, so a
    run that is cut short still gets to agents it has never measured."""
    if not agents:
        return []
    known = await redis_client.hmget(LATEST, [_field(a.id, source) for a in agents])
    unread = {a.id for a, v in zip(agents, known, strict=True) if v is None}
    return sorted(agents, key=lambda a: a.id not in unread)


async def _announce(redis_client: Any, messages: Sequence[tuple[str, str]]) -> None:
    """Publish to the live ticker. Best effort: the readings are queued."""
    if not messages:
        return
    try:
        pipe = redis_client.pipeline(transaction=False)
        for channel, body in messages:
            pipe.publish(channel, body)
        await pipe.execute()
    except Exception as e:  # noqa: BLE001
        log.warning("redis publish failed: %s", e)


# ---------------------------------------------------------------- storing


async def flush(session: AsyncSession, redis_client: Any, *, budget_s: float = 240) -> dict[str, int]:
    """Move queued readings into Postgres. Stops at the time budget; the
    rest stays queued for the next window."""
    stored = repeats = 0
    deadline = time.monotonic() + budget_s
    while time.monotonic() < deadline:
        entries = await redis_client.xrange(STREAM, count=BATCH)
        if not entries:
            break
        rows = [e for _, e in entries if _storable(e)]
        doubtful = [r for r in rows if r.get("check")]
        if doubtful:
            current = await _latest_from_db(session, sorted({r["a"] for r in doubtful}))
            keep = []
            for r in rows:
                key = _field(r["a"], r["s"])
                if r.get("check") and current.get(key) == float(r["v"]):
                    repeats += 1
                    continue
                keep.append(r)
            rows = keep
        await _insert_signals(session, rows)
        await _insert_spikes(session, [r for r in rows if r.get("spike")])
        await session.commit()
        await redis_client.xdel(STREAM, *[i for i, _ in entries])
        stored += len(rows)
    return {
        "stored": stored,
        "repeats": repeats,
        "left": int(await redis_client.xlen(STREAM)),
    }


def _storable(entry: dict[str, str]) -> bool:
    """False for a value the column can't hold. Trying it would fail the
    batch every window and hold up everything queued behind it."""
    if abs(float(entry["v"])) < VALUE_LIMIT:  # also False for NaN
        return True
    log.error("dropped unstorable reading: %s %s = %s", entry["a"], entry["s"], entry["v"])
    return False


async def _insert_signals(session: AsyncSession, rows: Sequence[dict[str, str]]) -> None:
    if not rows:
        return
    # The join drops readings for agents deleted since they were queued,
    # which would otherwise fail the whole batch on the foreign key.
    await session.execute(
        text(
            """
            INSERT INTO signals (id, captured_at, agent_id, source, value)
            SELECT t.id, t.ts, t.aid, CAST(t.src AS signal_source), CAST(t.val AS numeric)
            FROM unnest(CAST(:ids AS uuid[]), CAST(:ts AS timestamptz[]),
                        CAST(:aids AS uuid[]), CAST(:srcs AS text[]),
                        CAST(:vals AS float8[])) AS t(id, ts, aid, src, val)
            JOIN agents a ON a.id = t.aid
            ON CONFLICT DO NOTHING
            """
        ),
        {
            "ids": [UUID(r["id"]) for r in rows],
            "ts": [datetime.fromisoformat(r["t"]) for r in rows],
            "aids": [UUID(r["a"]) for r in rows],
            "srcs": [r["s"] for r in rows],
            "vals": [float(r["v"]) for r in rows],
        },
    )


async def _insert_spikes(session: AsyncSession, rows: Sequence[dict[str, str]]) -> None:
    if not rows:
        return
    await session.execute(
        text(
            """
            INSERT INTO events (id, kind, agent_id, payload, created_at)
            SELECT t.id, CAST('signal_spike' AS event_kind), t.aid,
                   CAST(t.payload AS jsonb), t.ts
            FROM unnest(CAST(:ids AS uuid[]), CAST(:aids AS uuid[]),
                        CAST(:payloads AS text[]), CAST(:ts AS timestamptz[]))
                 AS t(id, aid, payload, ts)
            JOIN agents a ON a.id = t.aid
            ON CONFLICT DO NOTHING
            """
        ),
        {
            "ids": [UUID(r["id"]) for r in rows],
            "aids": [UUID(r["a"]) for r in rows],
            "payloads": [r["spike"] for r in rows],
            "ts": [datetime.fromisoformat(r["t"]) for r in rows],
        },
    )


async def _latest_from_db(
    session: AsyncSession, agent_ids: Sequence[str] | None = None
) -> dict[str, float]:
    rows = await session.execute(
        text(
            """
            SELECT a.id AS agent_id, src.name AS source, v.value::float AS value
            FROM agents a
            CROSS JOIN unnest(enum_range(NULL::signal_source)) AS src(name)
            CROSS JOIN LATERAL (
                SELECT s.value FROM signals s
                WHERE s.agent_id = a.id AND s.source = src.name
                ORDER BY s.captured_at DESC LIMIT 1
            ) v
            WHERE CAST(:ids AS uuid[]) IS NULL OR a.id = ANY(CAST(:ids AS uuid[]))
            """
        ),
        {"ids": [UUID(a) for a in agent_ids] if agent_ids is not None else None},
    )
    return {_field(r.agent_id, r.source): float(r.value) for r in rows}


async def reseed_if_due(session: AsyncSession, redis_client: Any) -> bool:
    """Rebuild the last-value memory from the database once a day, so
    rows corrected or deleted there are noticed here."""
    today = f"{datetime.now(UTC):%Y-%m-%d}"
    if await redis_client.get(SEEDED) == today:
        return False
    values = await _latest_from_db(session)
    # Readings still queued are newer than anything in the database.
    cursor = "-"
    while entries := await redis_client.xrange(STREAM, min=cursor, count=BATCH):
        for _, e in entries:
            values[_field(e["a"], e["s"])] = float(e["v"])
        cursor = f"({entries[-1][0]}"
    pipe = redis_client.pipeline(transaction=True)
    pipe.delete(LATEST)
    items = [(k, repr(v)) for k, v in values.items()]
    for i in range(0, len(items), BATCH):
        pipe.hset(LATEST, mapping=dict(items[i : i + BATCH]))
    pipe.set(SEEDED, today)
    await pipe.execute()
    return True


# ------------------------------------------------------------- agent list


async def cache_agents(redis_client: Any, agents: Sequence[AgentRow]) -> None:
    body = json.dumps([{**asdict(a), "id": str(a.id)} for a in agents])
    # Text-safe so the client can keep decode_responses on.
    await redis_client.set(AGENTS, zlib.compress(body.encode()).hex())


async def cached_agents(redis_client: Any) -> list[AgentRow] | None:
    raw = await redis_client.get(AGENTS)
    if raw is None:
        return None
    rows = json.loads(zlib.decompress(bytes.fromhex(raw)))
    return [AgentRow(**{**r, "id": UUID(r["id"])}) for r in rows]
