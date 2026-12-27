"""Ingestor base class.

Each ingestor implements ``fetch``: one batch of readings for a list of
admitted agents. Storing them, spotting spikes and announcing changes is
``ingestion.write``, so individual sources never think about it.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar
from uuid import UUID

import httpx
import redis.asyncio as redis_async
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ingestion.config import Settings
from ingestion.enums import SignalSource
from ingestion.write import SignalReading as SignalReading
from ingestion.write import write_readings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentRow:
    """The slice of agents needed by ingestors — anti-corruption layer.

    ``package_names`` carries package-manager identifiers (``npm``,
    ``pypi``, ``cargo``, ``dockerhub``) and ``facts`` holds the
    JSONB-backed enrichment fields (FM modality, ``wikipedia_title``,
    ``discord_invite_code``, …). Both are merge-extensible: adding a
    new ingestor that reads ``package_names["dockerhub"]`` or
    ``facts["wikipedia_title"]`` doesn't require a migration.
    """

    id: UUID
    slug: str
    name: str
    github_repo: str | None
    hf_org: str | None
    hf_model_ids: list[str] | None
    package_names: dict[str, str] | None
    arxiv_ids: list[str] | None
    facts: dict[str, Any] | None
    entity_kind: str


class Ingestor(ABC):
    """Base class — subclass per signal kind, not per upstream API."""

    name: ClassVar[str]
    source: ClassVar[SignalSource]
    tier: ClassVar[str]  # "fast" | "medium" | "slow"

    def __init__(
        self, settings: Settings, http: httpx.AsyncClient | None = None
    ) -> None:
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
    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        """Return readings for the agents this ingestor can speak to.

        Implementations should silently drop agents lacking the relevant
        fields (e.g. github ingestors skip agents with no github_repo).
        """

    async def run(
        self, session: AsyncSession, agents: list[AgentRow], redis_client: Any
    ) -> dict[str, int]:
        """Fetch and write straight away. Used by the daily tier and the CLI;
        the others leave their readings in ``ingestion.buffer``."""
        try:
            readings = await self.fetch(agents)
        except Exception:  # noqa: BLE001 — one bad source can't kill the tier
            log.exception("ingestor %s fetch failed", self.name)
            return {"fetched": 0, "written": 0, "spiked": 0, "changed": 0}

        stats = await write_readings(
            session,
            redis_client,
            readings,
            spike_multiplier=self.settings.spike_multiplier,
        )
        log.info("ingestor %s: %d readings, %s", self.name, len(readings), stats)
        return {"fetched": len(readings), **stats}


# ---------------------------------------------------------------- helpers


async def load_admitted_agents(session: AsyncSession) -> list[AgentRow]:
    """Load every admitted agent — the work-list for one ingestion pass.

    Facts are pulled from the most-recent ``discovery_candidates``
    row's ``raw_payload`` rather than a column on agents (the schema
    keeps facts denormalized in raw_payload so we don't have to
    migrate every time a new fact-key shows up — Wikipedia title,
    Discord invite code, OpenRouter id, etc. all read from there).
    """
    rows = await session.execute(
        text(
            """
            SELECT a.id, a.slug, a.name, a.github_repo, a.hf_org,
                   a.hf_model_ids, a.package_names, a.arxiv_ids,
                   a.entity_kind,
                   dc.raw_payload AS facts
            FROM agents a
            LEFT JOIN LATERAL (
                SELECT raw_payload FROM discovery_candidates
                WHERE promoted_to_agent_id = a.id
                ORDER BY found_at DESC LIMIT 1
            ) dc ON true
            WHERE a.eligibility_status = 'admitted'
            """
        )
    )
    out: list[AgentRow] = []
    for r in rows:
        out.append(
            AgentRow(
                id=r[0],
                slug=r[1],
                name=r[2],
                github_repo=r[3],
                hf_org=r[4],
                hf_model_ids=r[5],
                package_names=r[6],
                arxiv_ids=r[7],
                entity_kind=r[8],
                facts=r[9],
            )
        )
    return out


async def open_redis(settings: Settings) -> Any:
    return redis_async.from_url(settings.redis_url, decode_responses=True)
