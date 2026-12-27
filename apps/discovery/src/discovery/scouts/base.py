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

    async def batches(self, size: int = 100) -> AsyncIterator[list[Candidate]]:
        """What the source has, in batches, so a long pass that fails
        partway keeps what it found. Doesn't touch the database."""
        batch: list[Candidate] = []
        try:
            async for cand in self.discover():
                batch.append(cand)
                if len(batch) >= size:
                    yield batch
                    batch = []
        except httpx.HTTPError as e:
            log.warning("scout %s stopped early: %s", self.name, e)
        if batch:
            yield batch


async def queue_candidates(redis_client: Any, candidates: Sequence[Candidate]) -> None:
    """Leave candidates for the next database window. The queue is a hash
    keyed by (source, source_id), so one seen again replaces itself."""
    fields = {f"{c.source.value}|{c.source_id}": _to_json(c.raw_payload) for c in candidates}
    if fields:
        await redis_client.hset(QUEUE, mapping=fields)


async def insert_candidates(
    session: AsyncSession, candidates: Sequence[Candidate]
) -> int:
    """Store candidates in one statement; return how many were new.

    Two kinds of row are updated when seen again:

    - a promoted candidate whose raw_payload was nulled gets it back. That
      payload is the agent's facts store (openrouter_id etc.) and older
      retention runs stripped it;
    - a rejected candidate that now passes (``listing`` is set by
      ``discovery.vet``) goes back in the queue. A rejection used to be
      for good, even when it was made on a name alone.

    ``xmax = 0`` tells a fresh insert apart from those.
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
                SET raw_payload = EXCLUDED.raw_payload, rejection_reason = NULL
                WHERE (discovery_candidates.raw_payload IS NULL
                       AND discovery_candidates.promoted_to_agent_id IS NOT NULL)
                   OR (discovery_candidates.rejection_reason IS NOT NULL
                       AND discovery_candidates.promoted_to_agent_id IS NULL
                       AND EXCLUDED.raw_payload -> 'listing' IS NOT NULL)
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
