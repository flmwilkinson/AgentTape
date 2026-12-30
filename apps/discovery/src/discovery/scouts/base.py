"""Scout base class.

A scout is a single source-of-discovery: GitHub, HF, MCP, HN, arXiv, packages.
Each implementation produces ``Candidate`` rows; the base class handles the
boilerplate of writing them to ``discovery_candidates`` with idempotent
``ON CONFLICT (source, source_id) DO NOTHING`` semantics so re-running a
scout never produces duplicates.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from discovery.config import Settings
from discovery.enums import DiscoverySource

log = logging.getLogger(__name__)

# Candidates waiting for the next database window.
QUEUE = "q:candidates"


@dataclass
class Candidate:
    """One unit of discovery — a thing that *might* become an agent."""

    source: DiscoverySource
    source_id: str  # repo full_name, HF model id, HN story id, arxiv id, ...
    raw_payload: dict[str, Any]


class Scout(ABC):
    name: ClassVar[str]
    interval_seconds: ClassVar[int]

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._http_owned = http is None
        self._http = http or httpx.AsyncClient(
            headers={"User-Agent": settings.user_agent},
            timeout=httpx.Timeout(20.0, connect=10.0),
            follow_redirects=True,
        )

    async def aclose(self) -> None:
        if self._http_owned:
            await self._http.aclose()

    @abstractmethod
    def discover(self) -> AsyncIterator[Candidate]:
        """Yield candidates from the source. Implementations are async generators."""

    async def _capped(self) -> AsyncIterator[Candidate]:
        cap = self.settings.max_candidates_per_run
        seen = 0
        async for cand in self.discover():
            seen += 1
            if seen > cap:
                log.info("scout %s hit cap of %d candidates", self.name, cap)
                return
            yield cand

    async def collect(self, redis_client: Any) -> int:
        """Run one pass into the Redis queue. No database.

        The queue is a hash keyed by (source, source_id), so a candidate
        seen again before the next window replaces itself.
        """
        queued = 0
        async for cand in self._capped():
            await redis_client.hset(
                QUEUE, f"{cand.source.value}|{cand.source_id}", _to_json(cand.raw_payload)
            )
            queued += 1
        log.info("scout %s queued %d candidates", self.name, queued)
        return queued

    async def run(self, session: AsyncSession) -> int:
        """Run one pass straight into the database; return count inserted."""
        inserted = 0
        seen = 0
        async for cand in self._capped():
            seen += 1
            if await insert_candidate(session, cand.source.value, cand.source_id, _to_json(cand.raw_payload)):
                inserted += 1
        await session.commit()
        log.info("scout %s saw %d, inserted %d new candidates", self.name, seen, inserted)
        return inserted


async def insert_candidate(
    session: AsyncSession, source: str, source_id: str, payload: str
) -> bool:
    """Insert a new candidate; return True iff a new row was added.

    On conflict, a promoted candidate whose raw_payload was nulled
    gets it back. That payload is the agent's facts store
    (openrouter_id etc.) and older retention runs stripped it, so
    re-seeing the candidate heals the agent. ``xmax = 0`` tells a
    fresh insert apart from that repair update.
    """
    result = await session.execute(
        text(
            """
            INSERT INTO discovery_candidates (id, source, source_id, raw_payload)
            VALUES (gen_random_uuid(), CAST(:source AS discovery_source), :sid, CAST(:payload AS jsonb))
            ON CONFLICT (source, source_id) DO UPDATE
                SET raw_payload = EXCLUDED.raw_payload
                WHERE discovery_candidates.raw_payload IS NULL
                  AND discovery_candidates.promoted_to_agent_id IS NOT NULL
            RETURNING (xmax = 0) AS inserted
            """
        ),
        {
            "source": source,
            "sid": source_id,
            "payload": payload,
        },
    )
    row = result.first()
    return bool(row and row[0])


def _to_json(payload: dict[str, Any]) -> str:
    import json

    def default(o: Any) -> str:
        return str(o)

    return json.dumps(payload, default=default)
