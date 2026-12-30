"""Daily cleanup that bounds the append-only tables."""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, text

from scoring.db import engine as get_engine
from scoring.db import session_factory

log = logging.getLogger(__name__)

# Retention defaults — same numbers the standalone script uses. Kept
# inline so this path is self-contained.
SIGNALS_DAYS = 90
SCORES_DAYS = 90
EVENTS_DAYS = 30
CANDIDATES_DAYS = 14


async def run_retention() -> dict[str, int]:
    """Daily retention pass that bounds append-only table growth.

    Rules:
      • signals — drop rows older than SIGNALS_DAYS, except
        ``benchmark_score`` (Quality history matters, low volume) and
        the latest row per (agent, source), which is the current value.
      • scores — downsample older than SCORES_DAYS to one row per
        agent per day, so the "all" window on the score chart still
        carries a long-term trend line.
      • events — drop rows older than EVENTS_DAYS.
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
    dc_cutoff = datetime.now(UTC) - timedelta(days=CANDIDATES_DAYS)

    affected: dict[str, int] = {}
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
    return affected
