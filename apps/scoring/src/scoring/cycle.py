"""Scoring's turn in each update.

Ingestion decides when the database is woken (``ingestion.update``) and
sets ``cycle:collected`` in Redis when it has written its readings. This
loop sees the new time, does everything scoring needs to do, and sets
``cycle:scored``, which is what the API waits for:

- recompute every score
- snapshot every index
- on the first update after Monday 03:00 UTC, rebalance the indexes
- on the first update after 04:00 UTC, delete old history

Scores used to be recomputed on every incoming reading as well as every
hour, so the database never got the five quiet minutes it needs to
suspend.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, text
from sqlalchemy.ext.asyncio import AsyncSession

from scoring.compute import all_admitted_agent_ids, recompute_agents
from scoring.db import engine as get_engine
from scoring.db import session_factory
from scoring.indexes import ensure_indexes, rebalance_all, snapshot_all_indexes

log = logging.getLogger(__name__)

POLL_SECONDS = 2  # reads Redis only; the database is awake while we wait


async def run_forever(redis_client: Any) -> None:
    tried: str | None = None
    while True:
        try:
            collected = await redis_client.get("cycle:collected")
            scored = await redis_client.get("cycle:scored")
            # Once per update, even if it fails: retrying in a loop would
            # keep the database awake.
            if collected and collected != tried and (scored is None or scored < collected):
                tried = collected
                await run_cycle(redis_client)
        except Exception:  # noqa: BLE001
            log.exception("scoring update failed; waiting for the next one")
        await asyncio.sleep(POLL_SECONDS)


async def run_cycle(redis_client: Any, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    out: dict[str, Any] = {}
    async with session_factory()() as session:
        ids = await all_admitted_agent_ids(session)
        out["scores"] = await recompute_agents(session, ids, redis_client)
        if await rebalance_due(session, now):
            await ensure_indexes(session)
            out["rebalance"] = await rebalance_all(session, redis_client)
        out["indexes"] = await snapshot_all_indexes(session)
    # The site can show the new scores while old history is tidied up.
    await redis_client.set("cycle:scored", datetime.now(UTC).isoformat())
    today = f"{now:%Y-%m-%d}"
    if now.hour >= 4 and await redis_client.get("cycle:tidied") != today:
        await redis_client.set("cycle:tidied", today)
        await retention_cleanup()
    log.info("scoring update: %s", out["scores"])
    return out


def last_rebalance_time(now: datetime) -> datetime:
    """The most recent Monday 03:00 UTC."""
    monday = (now - timedelta(days=now.weekday())).replace(
        hour=3, minute=0, second=0, microsecond=0
    )
    return monday if monday <= now else monday - timedelta(days=7)


async def rebalance_due(session: AsyncSession, now: datetime) -> bool:
    last = (await session.execute(text("SELECT max(run_at) FROM rebalances"))).scalar()
    return last is None or last < last_rebalance_time(now)


# ------------------------------------------------------------ retention

SIGNALS_DAYS = 90
SCORES_DAYS = 90
EVENTS_DAYS = 30
CANDIDATES_DAYS = 14
FULL_SNAPSHOT_DAYS = 2


async def retention_cleanup() -> None:
    """Daily retention pass that bounds append-only table growth.

    Rules:
      • signals — drop rows older than SIGNALS_DAYS, except
        ``benchmark_score`` (Quality history matters, low volume) and
        the latest row per (agent, source), which is the current value.
      • scores — downsample older than SCORES_DAYS to one row per
        agent per day, so the "all" window on the score chart still
        carries a long-term trend line.
      • events — drop rows older than EVENTS_DAYS.
      • index_snapshots — one an hour once older than
        FULL_SNAPSHOT_DAYS; they are taken at every update.
      • discovery_candidates.raw_payload — null out for rejected
        candidates older than CANDIDATES_DAYS, keeping the row for
        audit but dropping the bulky JSONB. Promoted candidates keep
        theirs: it is the agent's facts store.

    After the deletes, VACUUM ANALYZE each affected table so Postgres
    actually reclaims the space rather than leaving dead tuples.
    Uses plain VACUUM (not VACUUM FULL) so the cleanup can run while
    the app is live.
    """
    sig_cutoff = datetime.now(UTC) - timedelta(days=SIGNALS_DAYS)
    score_cutoff = datetime.now(UTC) - timedelta(days=SCORES_DAYS)
    event_cutoff = datetime.now(UTC) - timedelta(days=EVENTS_DAYS)
    snapshot_cutoff = datetime.now(UTC) - timedelta(days=FULL_SNAPSHOT_DAYS)
    dc_cutoff = datetime.now(UTC) - timedelta(days=CANDIDATES_DAYS)

    affected: dict[str, int] = {}
    try:
        async with session_factory()() as session:
            for label, sql, params in (
                (
                    "signals",
                    """
                    DELETE FROM signals s
                    WHERE s.captured_at < :cutoff
                      AND s.source::text != 'benchmark_score'
                      -- Never delete the latest reading for an
                      -- (agent, source). Ingestors write on change
                      -- only, so a stable signal's newest row can be
                      -- months old and still be the current value.
                      -- Deleting it made the pillar read Unrated, and
                      -- an ingestion outage longer than SIGNALS_DAYS
                      -- wiped every model's scoring inputs at once.
                      AND EXISTS (
                          SELECT 1 FROM signals newer
                          WHERE newer.agent_id = s.agent_id
                            AND newer.source = s.source
                            AND newer.captured_at > s.captured_at
                      )
                    """,
                    {"cutoff": sig_cutoff},
                ),
                (
                    "scores_downsample",
                    """
                    DELETE FROM scores
                    WHERE id IN (
                        SELECT id FROM (
                            SELECT id,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY agent_id,
                                                    date_trunc('day', computed_at)
                                       ORDER BY computed_at ASC
                                   ) AS rn
                            FROM scores
                            WHERE computed_at < :cutoff
                        ) ranked
                        WHERE rn > 1
                    )
                    """,
                    {"cutoff": score_cutoff},
                ),
                (
                    "events",
                    "DELETE FROM events WHERE created_at < :cutoff",
                    {"cutoff": event_cutoff},
                ),
                (
                    "index_snapshots_thin",
                    """
                    DELETE FROM index_snapshots
                    WHERE id IN (
                        SELECT id FROM (
                            SELECT id, ROW_NUMBER() OVER (
                                PARTITION BY index_id, date_trunc('hour', captured_at)
                                ORDER BY captured_at DESC
                            ) AS rn
                            FROM index_snapshots
                            WHERE captured_at < :cutoff
                        ) ranked
                        WHERE rn > 1
                    )
                    """,
                    {"cutoff": snapshot_cutoff},
                ),
                (
                    "discovery_candidates_payload",
                    """
                    UPDATE discovery_candidates
                    SET raw_payload = NULL
                    WHERE raw_payload IS NOT NULL
                      AND found_at < :cutoff
                      -- Rejected candidates only. A promoted
                      -- candidate's raw_payload IS the agent's facts
                      -- store (openrouter_id, modality, pricing, ...)
                      -- that ingestion and the API read via
                      -- load_admitted_agents / _extract_facts.
                      -- Nulling it silently disabled every
                      -- facts-keyed signal two weeks after admission.
                      AND promoted_to_agent_id IS NULL
                      AND rejection_reason IS NOT NULL
                    """,
                    {"cutoff": dc_cutoff},
                ),
            ):
                r = cast(CursorResult[Any], await session.execute(text(sql), params))
                affected[label] = r.rowcount if r.rowcount is not None else -1
            await session.commit()
        log.info("retention deletes: %s", affected)
    except Exception:  # noqa: BLE001
        log.exception("retention deletes failed")
        return

    # VACUUM outside the transaction — Postgres rejects VACUUM inside
    # one. AUTOCOMMIT isolation does the right thing.
    try:
        eng = get_engine()
        async with eng.connect() as conn:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            for tbl in ("signals", "scores", "events", "discovery_candidates"):
                try:
                    await conn.execute(text(f"VACUUM ANALYZE {tbl}"))
                except Exception as e:  # noqa: BLE001
                    log.warning("VACUUM %s failed: %s", tbl, e)
        log.info("retention vacuum done")
    except Exception:  # noqa: BLE001
        log.exception("retention vacuum stage failed")
