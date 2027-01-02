"""Ingestor base class.

Each ingestor implements ``fetch`` (one batch of readings for a list of
admitted agents) and ``normalize`` (turn the upstream payload into a
list of :class:`SignalReading`). ``collect`` hands them to
``ingestion.queue``, which dedupes, checks for spikes, announces changes
on Redis pub/sub and queues them for the next database window — so
individual sources never have to think about that plumbing.
"""
from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar
from uuid import UUID

import httpx
import redis.asyncio as redis_async
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ingestion.config import Settings
from ingestion.enums import SignalSource

log = logging.getLogger(__name__)

NO_DATA = -1.0
"""Reading for "looked, and there is nothing to measure".

The last reading stands until a new one replaces it, so sending nothing
would leave an old value counting for ever. No real reading is negative:
the scorer and the site treat one as no reading at all.
"""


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


@dataclass
class SignalReading:
    agent_id: UUID
    source: SignalSource
    value: float
    captured_at: datetime


class Ingestor(ABC):
    """Base class — subclass per signal kind, not per upstream API."""

    name: ClassVar[str]
    source: ClassVar[SignalSource]
    tier: ClassVar[str]  # "fast" | "medium" | "slow"
    # True for ingestors that match and write benchmark tables
    # themselves. They implement ``run`` instead of ``fetch`` and are
    # held back until the next database window.
    needs_database: ClassVar[bool] = False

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

    async def collect(self, agents: list[AgentRow], redis_client: Any) -> dict[str, int]:
        """One pass: fetch, then queue what changed. No database."""
        from ingestion.queue import enqueue

        try:
            readings = await self.fetch(agents)
        except Exception:  # noqa: BLE001 — one bad source can't kill the tier
            log.exception("ingestor %s fetch failed", self.name)
            return {"fetched": 0, "written": 0, "spiked": 0, "changed": 0}
        stats = await enqueue(
            redis_client,
            readings,
            {a.id: a.slug for a in agents},
            spike_multiplier=self.settings.spike_multiplier,
        )
        log.info("ingestor %s: %s", self.name, stats)
        return stats

    async def run(
        self, session: AsyncSession, agents: list[AgentRow], redis_client: Any
    ) -> dict[str, int]:
        """Fetch and store in one go. Only for ``needs_database`` ingestors."""
        raise NotImplementedError(f"{self.name} collects through the queue")


# ---------------------------------------------------------------- helpers


def tick_messages(
    r: SignalReading,
    prior: float | None,
    slug: str | None,
    spike: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    """(channel, body) pairs announcing a changed reading live, and the
    spike it caused."""
    messages: list[dict[str, Any]] = [
        {
            "kind": "signal_changed",
            "tick": "initial" if prior is None else "change",
            "agent_id": str(r.agent_id),
            "agent_slug": slug,
            "source": r.source.value,
            "value": r.value,
            "prior": prior,
            "captured_at": r.captured_at.isoformat(),
        }
    ]
    if spike is not None:
        messages.append(spike)
    channels = ["events.global", *([f"events.agent.{slug}"] if slug else [])]
    return [(c, body) for body in map(json.dumps, messages) for c in channels]


def spike_payload(r: SignalReading, prior: float, slug: str | None) -> dict[str, Any]:
    return {
        "kind": "signal_spike",
        "agent_id": str(r.agent_id),
        "agent_slug": slug,
        "source": r.source.value,
        "prior": prior,
        "value": r.value,
        "multiplier": (r.value / prior) if prior else None,
        "captured_at": r.captured_at.isoformat(),
    }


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
