"""Write a batch of readings to the database in one statement.

The database is billed for every minute it is awake, so ingestion holds
readings in memory or Redis and hands them over in bulk. Nothing here
runs once per reading.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ingestion.enums import SignalSource

log = logging.getLogger(__name__)


@dataclass
class SignalReading:
    agent_id: UUID
    source: SignalSource
    value: float
    captured_at: datetime


async def write_readings(
    session: AsyncSession,
    redis_client: Any,
    readings: Sequence[SignalReading],
    *,
    spike_multiplier: float,
    history_gap: timedelta = timedelta(0),
) -> dict[str, int]:
    """Store readings that changed, record spikes and announce both.

    ``latest_signals`` always gets a changed value. ``signals``, the
    history behind the charts, gets it only when the last row for that
    agent and source is at least ``history_gap`` old, so collecting more
    often doesn't fill the disk. A value skipped that way is written by
    the first later batch that carries it.

    A reading for an agent that no longer exists is dropped.
    """
    if not readings:
        return {"written": 0, "changed": 0, "spiked": 0, "deduped": 0}
    rows = (
        await session.execute(
            text(
                """
                WITH incoming AS (
                    SELECT DISTINCT ON (t.agent_id, t.source)
                        t.agent_id, CAST(t.source AS signal_source) AS source,
                        CAST(t.value AS numeric(20, 6)) AS value, t.captured_at
                    FROM unnest(
                        CAST(:agent_ids AS uuid[]), CAST(:sources AS text[]),
                        CAST(:values AS float8[]), CAST(:times AS timestamptz[])
                    ) AS t(agent_id, source, value, captured_at)
                    ORDER BY t.agent_id, t.source, t.captured_at DESC
                ),
                compared AS (
                    SELECT i.*, a.slug, l.value AS prior,
                           l.recorded_value, l.recorded_at
                    FROM incoming i
                    JOIN agents a ON a.id = i.agent_id
                    LEFT JOIN latest_signals l
                        ON l.agent_id = i.agent_id AND l.source = i.source
                    WHERE l.captured_at IS NULL OR i.captured_at >= l.captured_at
                ),
                history AS (
                    INSERT INTO signals (id, captured_at, agent_id, source, value)
                    SELECT gen_random_uuid(), captured_at, agent_id, source, value
                    FROM compared
                    WHERE value IS DISTINCT FROM recorded_value
                      AND (recorded_at IS NULL
                           OR captured_at >= recorded_at + CAST(:gap AS interval))
                    RETURNING agent_id, source
                ),
                latest AS (
                    INSERT INTO latest_signals AS l (agent_id, source, value, captured_at)
                    SELECT agent_id, source, value, captured_at FROM compared
                    WHERE value IS DISTINCT FROM prior
                    ON CONFLICT (agent_id, source) DO UPDATE
                        SET value = excluded.value, captured_at = excluded.captured_at
                )
                SELECT c.agent_id, c.slug, c.source::text AS source,
                       c.value::float8 AS value, c.prior::float8 AS prior,
                       c.recorded_value::float8 AS recorded_value,
                       c.captured_at, h.agent_id IS NOT NULL AS recorded
                FROM compared c
                LEFT JOIN history h USING (agent_id, source)
                WHERE c.value IS DISTINCT FROM c.prior OR h.agent_id IS NOT NULL
                """
            ),
            {
                "agent_ids": [r.agent_id for r in readings],
                "sources": [r.source.value for r in readings],
                "values": [float(r.value) for r in readings],
                "times": [r.captured_at for r in readings],
                "gap": history_gap,
            },
        )
    ).all()

    ticks: list[tuple[str, dict[str, Any]]] = []
    spikes: list[tuple[str, dict[str, Any]]] = []
    changed = written = 0
    for r in rows:
        written += bool(r.recorded)
        base = {
            "agent_id": str(r.agent_id),
            "agent_slug": r.slug,
            "source": r.source,
            "value": r.value,
            "captured_at": r.captured_at.astimezone(UTC).isoformat(),
        }
        if r.value != r.prior:
            changed += r.prior is not None
            tick = "initial" if r.prior is None else "change"
            ticks.append(
                (r.slug, {"kind": "signal_changed", "tick": tick, "prior": r.prior, **base})
            )
        # Against the last value in history, which is up to an hour old, so
        # a jump split over several collections still counts. A rise from 0
        # is a first reading, not a spike.
        before = r.recorded_value
        if r.recorded and before and before > 0 and r.value >= before * spike_multiplier:
            spikes.append(
                (
                    r.slug,
                    {
                        "kind": "signal_spike",
                        "prior": before,
                        "multiplier": r.value / before,
                        **base,
                    },
                )
            )
    await insert_events(session, "signal_spike", [p for _, p in spikes])
    await session.commit()
    await publish(redis_client, ticks + spikes)
    return {
        "written": written,
        "changed": changed,
        "spiked": len(spikes),
        "deduped": len(readings) - len(rows),
    }


async def insert_events(
    session: AsyncSession, kind: str, payloads: Sequence[dict[str, Any]]
) -> None:
    if not payloads:
        return
    await session.execute(
        text(
            """
            INSERT INTO events (id, kind, agent_id, payload)
            SELECT gen_random_uuid(), CAST(:kind AS event_kind), t.agent_id,
                   CAST(t.payload AS jsonb)
            FROM unnest(CAST(:agent_ids AS uuid[]), CAST(:payloads AS text[]))
                AS t(agent_id, payload)
            """
        ),
        {
            "kind": kind,
            "agent_ids": [UUID(p["agent_id"]) for p in payloads],
            "payloads": [json.dumps(p) for p in payloads],
        },
    )


async def publish(
    redis_client: Any, messages: Sequence[tuple[str | None, dict[str, Any]]]
) -> None:
    """Send each message to its agent's channel, and all but the plain
    readings to the site-wide one: an update can bring thousands, and every
    open browser tab would receive them."""
    try:
        pipe = redis_client.pipeline(transaction=False)
        for slug, payload in messages:
            body = json.dumps(payload)
            if payload["kind"] != "signal_changed":
                pipe.publish("events.global", body)
            if slug:
                pipe.publish(f"events.agent.{slug}", body)
        await pipe.execute()
    except Exception as e:  # noqa: BLE001
        log.warning("redis publish failed: %s", e)
