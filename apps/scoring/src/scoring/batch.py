"""Everything a recompute needs from the database, loaded in a few queries.

Scoring used to read each agent's signals one at a time (~50 queries an
agent), which took 43 minutes over 3,700 agents and kept the database
awake for all of it. Here the same facts arrive in three queries, and
the formulas in ``compute`` read them from memory.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from scoring.enums import SignalSource

MOMENTUM_DAYS = 7
WRITE_CHUNK = 1000


def is_no_data(value: Any) -> bool:
    """No metric can be negative. Ingestion stores -1 when it looked and
    there was nothing to measure, such as the share of issues closed in a
    month when none were opened. It replaces the last reading, which would
    otherwise count for ever."""
    return float(value) < 0


@dataclass
class ScoringBatch:
    """Inputs for one recompute, keyed by agent (and source)."""

    kinds: dict[UUID, str] = field(default_factory=dict)
    slugs: dict[UUID, str] = field(default_factory=dict)
    flags: dict[UUID, dict[str, Any] | None] = field(default_factory=dict)
    closed_source: set[UUID] = field(default_factory=set)
    latest: dict[tuple[UUID, str], float] = field(default_factory=dict)
    week_ago: dict[tuple[UUID, str], float] = field(default_factory=dict)
    previous: dict[UUID, Row[Any]] = field(default_factory=dict)


# One index probe per (agent, source): reads the newest row at or
# before the cutoff without scanning the table's history.
_VALUES_SQL = """
    SELECT a.id AS agent_id, src.name AS source, v.value::float AS value, v.captured_at
    FROM unnest(CAST(:ids AS uuid[])) AS a(id)
    CROSS JOIN unnest(CAST(:sources AS text[])) AS src(name)
    CROSS JOIN LATERAL (
        SELECT s.value, s.captured_at FROM signals s
        WHERE s.agent_id = a.id
          AND s.source = CAST(src.name AS signal_source)
          AND s.captured_at <= :cutoff
        ORDER BY s.captured_at DESC LIMIT 1
    ) v
"""


async def load_batch(
    session: AsyncSession,
    agent_ids: Sequence[UUID],
    sources: Iterable[SignalSource],
    max_age_days: Mapping[SignalSource, int] | None = None,
) -> ScoringBatch:
    """``max_age_days``: sources whose latest reading expires, and when."""
    batch = ScoringBatch()
    ids = list(agent_ids)
    if not ids:
        return batch
    names = sorted({s.value for s in sources})
    now = datetime.now(UTC)
    oldest = {
        s.value: now - timedelta(days=days) for s, days in (max_age_days or {}).items()
    }

    for row in await session.execute(
        text(
            """
            SELECT id, slug, entity_kind, manipulation_flags,
                   eligibility_reasons->>'closed_source' = 'true' AS closed_source
            FROM agents WHERE id = ANY(CAST(:ids AS uuid[]))
            """
        ),
        {"ids": ids},
    ):
        batch.slugs[row.id] = row.slug
        batch.kinds[row.id] = row.entity_kind or "application"
        batch.flags[row.id] = row.manipulation_flags or None
        if row.closed_source:
            batch.closed_source.add(row.id)

    # The current cutoff sits a day ahead so a reading stamped by a
    # slightly fast clock still counts as the latest.
    for target, cutoff in (
        (batch.latest, now + timedelta(days=1)),
        (batch.week_ago, now - timedelta(days=MOMENTUM_DAYS)),
    ):
        for row in await session.execute(
            text(_VALUES_SQL), {"ids": ids, "sources": names, "cutoff": cutoff}
        ):
            if is_no_data(row.value):
                continue
            if target is batch.latest and row.source in oldest:
                if row.captured_at < oldest[row.source]:
                    continue
            target[(row.agent_id, row.source)] = float(row.value)

    for row in await session.execute(
        text(
            """
            SELECT p.* FROM unnest(CAST(:ids AS uuid[])) AS a(id)
            CROSS JOIN LATERAL (
                SELECT agent_id, agent_score, adoption, quality, momentum,
                       community, efficiency
                FROM scores WHERE agent_id = a.id
                ORDER BY computed_at DESC LIMIT 1
            ) p
            """
        ),
        {"ids": ids},
    ):
        batch.previous[row.agent_id] = row
    return batch


SCORE_FIELDS = (
    "agent_score", "adoption", "quality", "momentum", "community",
    "efficiency", "manipulation_resistance",
)


async def insert_scores(
    session: AsyncSession, rows: Sequence[tuple[UUID, dict[str, float | None]]]
) -> None:
    """Write score rows in chunks. ``rows`` pairs an agent with its fields."""
    columns = ", ".join(SCORE_FIELDS)
    arrays = ", ".join(f"CAST(:{f} AS float8[])" for f in SCORE_FIELDS)
    for i in range(0, len(rows), WRITE_CHUNK):
        chunk = rows[i : i + WRITE_CHUNK]
        params: dict[str, Any] = {f: [r[1][f] for r in chunk] for f in SCORE_FIELDS}
        params["ids"] = [r[0] for r in chunk]
        await session.execute(
            text(
                f"""
                INSERT INTO scores (id, computed_at, agent_id, {columns})
                SELECT gen_random_uuid(), now(), t.*
                FROM unnest(CAST(:ids AS uuid[]), {arrays}) AS t
                """
            ),
            params,
        )


async def insert_score_events(
    session: AsyncSession, rows: Sequence[tuple[UUID, dict[str, Any]]]
) -> None:
    for i in range(0, len(rows), WRITE_CHUNK):
        chunk = rows[i : i + WRITE_CHUNK]
        await session.execute(
            text(
                """
                INSERT INTO events (id, kind, agent_id, payload)
                SELECT gen_random_uuid(), CAST('score_changed' AS event_kind),
                       t.aid, CAST(t.payload AS jsonb)
                FROM unnest(CAST(:ids AS uuid[]), CAST(:payloads AS text[]))
                     AS t(aid, payload)
                """
            ),
            {"ids": [r[0] for r in chunk], "payloads": [json.dumps(r[1]) for r in chunk]},
        )
