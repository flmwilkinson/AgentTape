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
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from discovery.config import Settings
from discovery.enums import DiscoverySource

log = logging.getLogger(__name__)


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

    async def collect(self) -> list[Candidate]:
        """One pass over the source. Doesn't touch the database."""
        cap = self.settings.max_candidates_per_run
        found: list[Candidate] = []
        async for cand in self.discover():
            if len(found) >= cap:
                log.info("scout %s hit cap of %d candidates", self.name, cap)
                break
            found.append(cand)
        return found

    async def run(self, session: AsyncSession) -> int:
        """Collect and store straight away; return how many were new."""
        found = await self.collect()
        inserted = await insert_candidates(session, found)
        await session.commit()
        log.info("scout %s saw %d, %d new", self.name, len(found), inserted)
        return inserted


async def insert_candidates(
    session: AsyncSession, candidates: Sequence[Candidate]
) -> int:
    """Store candidates in one statement; return how many were new.

    On conflict, a promoted candidate whose raw_payload was nulled gets
    it back. That payload is the agent's facts store (openrouter_id etc.)
    and older retention runs stripped it, so re-seeing the candidate
    heals the agent. ``xmax = 0`` tells a fresh insert apart from that
    repair update.
    """
    if not candidates:
        return 0
    unique = {(c.source.value, c.source_id): c for c in candidates}
    result = await session.execute(
        text(
            """
            INSERT INTO discovery_candidates (id, source, source_id, raw_payload)
            SELECT gen_random_uuid(), CAST(t.source AS discovery_source), t.sid,
                   CAST(t.payload AS jsonb)
            FROM unnest(CAST(:sources AS text[]), CAST(:sids AS text[]),
                        CAST(:payloads AS text[])) AS t(source, sid, payload)
            ON CONFLICT (source, source_id) DO UPDATE
                SET raw_payload = EXCLUDED.raw_payload
                WHERE discovery_candidates.raw_payload IS NULL
                  AND discovery_candidates.promoted_to_agent_id IS NOT NULL
            RETURNING (xmax = 0) AS inserted
            """
        ),
        {
            "sources": [source for source, _ in unique],
            "sids": [sid for _, sid in unique],
            "payloads": [_to_json(c.raw_payload) for c in unique.values()],
        },
    )
    return sum(1 for row in result if row.inserted)


def _to_json(payload: dict[str, Any]) -> str:
    import json

    def default(o: Any) -> str:
        return str(o)

    return json.dumps(payload, default=default)
