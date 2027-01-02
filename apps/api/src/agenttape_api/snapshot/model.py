"""Answers API requests from memory.

``ModelReader`` has the same methods as ``queries`` and returns the same
shapes, so routes don't know which one they're using. Lists, search,
movers and overviews come from the core snapshot held in memory;
per-agent series are fetched from Redis when asked for.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import numpy as np

from agenttape_api import queries
from agenttape_api.snapshot import store

log = logging.getLogger(__name__)

POLL_SECONDS = 5

Agent = dict[str, Any]


def _score_key(a: Agent) -> tuple[bool, float, str]:
    score = a["summary"]["score"]["agent_score"]
    return (score is None, -(score or 0.0), a["slug"])


SORTS: dict[str, Callable[[list[Agent]], list[Agent]]] = {
    "score": lambda agents: sorted(agents, key=_score_key),
    # Two stable passes: newest first, slug as the tie-breaker.
    "discovered": lambda agents: sorted(
        sorted(agents, key=lambda a: a["slug"]),
        key=lambda a: a["summary"]["discovered_at"],
        reverse=True,
    ),
    "name": lambda agents: sorted(
        agents, key=lambda a: (a["summary"]["name"].casefold(), a["slug"])
    ),
}


def thin(points: list[Any], most: int) -> list[Any]:
    """At most ``most`` points, evenly spread, always keeping the newest."""
    if len(points) <= most:
        return points
    step = -(-len(points) // max(1, most))
    return points[::-1][::step][::-1]


class Snapshot:
    """One build, indexed for lookups."""

    def __init__(self, core: dict[str, Any], embeddings: tuple[list[str], Any] | None) -> None:
        self.core = core
        self.version: str = core["version"]
        self.built_at: str = core["built_at"]
        agents: list[Agent] = core["agents"]
        for a in agents:
            s = a["summary"]
            a["slug"] = s["slug"]
            a["tagset"] = {(t["kind"], t["value"]) for t in a["tags"]}
            a["l_name"] = s["name"].lower()
            a["l_slug"] = s["slug"].lower()
            a["l_desc"] = (s["description"] or "").lower()
        self.by_id: dict[str, Agent] = {a["summary"]["id"]: a for a in agents}
        self.by_slug: dict[str, Agent] = {a["slug"]: a for a in agents}
        admitted = [a for a in agents if a["detail"]["eligibility_status"] == "admitted"]
        self.sorted = {name: order(admitted) for name, order in SORTS.items()}
        self.indexes: dict[str, dict[str, Any]] = {i["slug"]: i for i in core["indexes"]}
        self.embedding_ids: list[str] = []
        self.embedding_matrix: Any = None
        if embeddings is not None:
            ids, matrix = embeddings
            keep = [i for i, aid in enumerate(ids) if aid in self.by_id]
            self.embedding_ids = [ids[i] for i in keep]
            self.embedding_matrix = matrix[keep]


class ModelReader:
    def __init__(self, snapshot: Snapshot, redis_client: Any) -> None:
        self.snapshot = snapshot
        self._redis = redis_client

    # ------------------------------------------------------------ agents

    async def list_agents(
        self,
        *,
        q: str | None,
        tag_kind: str | None,
        tag_value: str | None,
        sort: str,
        limit: int,
        offset: int,
        entity_kind: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        needle = q.lower() if q else None
        hits = [
            a
            for a in self.snapshot.sorted.get(sort, self.snapshot.sorted["score"])
            if (entity_kind is None or a["summary"]["entity_kind"] == entity_kind)
            and (not (tag_kind and tag_value) or (tag_kind, tag_value) in a["tagset"])
            and (
                needle is None
                or needle in a["l_slug"]
                or needle in a["l_name"]
                or needle in a["l_desc"]
            )
        ]
        return [a["summary"] for a in hits[offset : offset + limit]], len(hits)

    async def get_agent_id(self, slug: str) -> UUID | None:
        a = self.snapshot.by_slug.get(slug)
        return UUID(a["summary"]["id"]) if a else None

    async def get_agent_by_slug(self, slug: str) -> dict[str, Any] | None:
        a = self.snapshot.by_slug.get(slug)
        if a is None:
            return None
        return {**a["summary"], **a["detail"], "tags": a["tags"]}

    async def compute_retention_badge(self, agent_id: Any) -> dict[str, Any] | None:
        badge: dict[str, Any] | None = self.snapshot.by_id[str(agent_id)]["retention"]
        return badge

    async def compute_openrouter_rank(self, agent_id: Any) -> dict[str, Any] | None:
        rank: dict[str, Any] | None = self.snapshot.by_id[str(agent_id)]["openrouter_rank"]
        return rank

    async def _series(self, daily_key: str, recent_key: str, agent_id: Any, since: float) -> Any:
        """(daily, recent) for one agent; daily only if the window needs it."""
        built = datetime.fromisoformat(self.snapshot.built_at).timestamp()
        recent = store.unpack(await self._redis.hget(recent_key, str(agent_id)))
        daily = None
        if since < built - store.RECENT_DAYS * 86400:
            daily = store.unpack(await self._redis.hget(daily_key, str(agent_id)))
        return daily, recent

    async def signals_for_agent(
        self, *, agent_id: UUID, sources: list[str] | None, since: datetime, limit: int
    ) -> list[dict[str, Any]]:
        """Every point of the last month; one a day before that. A long
        reply is thinned evenly, per source, to about ``limit`` points."""
        start = since.timestamp()
        daily, recent = await self._series(
            store.DAILY_SIGNALS, store.RECENT_SIGNALS, agent_id, start
        )
        merged: dict[str, list[list[float]]] = {}
        for part in (daily or {}, recent or {}):
            for source, points in part.items():
                if source in queries.RETIRED_SOURCES or (sources and source not in sources):
                    continue
                # A negative value means "nothing to measure", as in queries.
                kept = [p for p in points if p[0] >= start and p[1] >= 0]
                if kept:
                    merged.setdefault(source, []).extend(kept)
        cap = max(1, limit // max(1, len(merged)))
        return [
            {
                "source": source,
                "points": [
                    {"captured_at": datetime.fromtimestamp(t, UTC), "value": v}
                    for t, v in thin(merged[source], cap)
                ],
            }
            for source in sorted(merged)
        ]

    async def agent_score_history(
        self, *, agent_id: UUID, since: datetime, limit: int
    ) -> list[dict[str, Any]]:
        start = since.timestamp()
        daily, recent = await self._series(
            store.DAILY_SCORES, store.RECENT_SCORES, agent_id, start
        )
        recent = recent or []
        # ``recent`` opens with the last point before it, which is also
        # the last of ``daily``.
        older = [p for p in daily or [] if not recent or p[0] < recent[0][0]]
        points = [p for p in (*older, *recent) if p[0] >= start]
        return [
            {
                "captured_at": datetime.fromtimestamp(p[0], UTC),
                **dict(zip(store.SCORE_COLUMNS, p[1:], strict=True)),
            }
            for p in points[-limit:]
        ]

    async def benchmarks_for_agent(self, agent_id: UUID) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] | None = store.unpack(
            await self._redis.hget(store.BENCHMARKS, str(agent_id))
        )
        return rows or []

    async def breakdown_for_agent(self, agent_id: UUID) -> dict[str, Any]:
        raw = await self._redis.hget(store.BREAKDOWN, str(agent_id))
        found: dict[str, Any] = json.loads(raw) if raw else {}
        return found

    # ------------------------------------------------------------ vectors

    def _nearest(self, vector: Any, limit: int, skip: str | None = None) -> list[dict[str, Any]]:
        snap = self.snapshot
        if snap.embedding_matrix is None or not snap.embedding_ids:
            return []
        norm = float(np.linalg.norm(vector))
        if norm == 0:
            return []
        similarity = snap.embedding_matrix @ (vector / norm)
        out: list[dict[str, Any]] = []
        for i in np.argsort(-similarity, kind="stable"):
            a = snap.by_id[snap.embedding_ids[i]]
            if snap.embedding_ids[i] == skip or a["detail"]["eligibility_status"] != "admitted":
                continue
            # Opposite vectors go below 0, and rounding above 1.
            score = min(1.0, max(0.0, float(similarity[i])))
            out.append({"agent": a["summary"], "similarity": score})
            if len(out) == limit:
                break
        return out

    async def similar_agents(self, *, agent_id: UUID, limit: int) -> list[dict[str, Any]]:
        ids = self.snapshot.embedding_ids
        if str(agent_id) not in ids:
            return []
        vector = self.snapshot.embedding_matrix[ids.index(str(agent_id))]
        return self._nearest(vector, limit, skip=str(agent_id))

    async def vibe_search(self, *, embedding: list[float], limit: int) -> list[dict[str, Any]]:
        return self._nearest(np.asarray(embedding, dtype=np.float32), limit)

    # ------------------------------------------------------------ search

    async def text_search(
        self,
        *,
        q: str,
        limit: int,
        tag_kind: str | None = None,
        tag_value: str | None = None,
    ) -> list[dict[str, Any]]:
        """Name prefix, slug prefix, name, slug, description; then score."""
        needle = q.lower()
        ranked: list[list[Agent]] = [[] for _ in range(5)]
        for a in self.snapshot.sorted["score"]:
            if tag_kind and tag_value and (tag_kind, tag_value) not in a["tagset"]:
                continue
            if a["l_name"].startswith(needle):
                ranked[0].append(a)
            elif a["l_slug"].startswith(needle):
                ranked[1].append(a)
            elif needle in a["l_name"]:
                ranked[2].append(a)
            elif needle in a["l_slug"]:
                ranked[3].append(a)
            elif needle in a["l_desc"]:
                ranked[4].append(a)
        hits = [a for group in ranked for a in group][:limit]
        return [{"agent": a["summary"], "similarity": None} for a in hits]

    async def search_suggest(self, *, q: str, limit: int) -> list[dict[str, Any]]:
        needle = q.lower()
        tag_limit = max(1, min(2, limit // 4))
        agent_limit = max(1, limit - tag_limit)
        ranked: list[list[Agent]] = [[] for _ in range(4)]
        for a in self.snapshot.sorted["score"]:
            if a["l_name"].startswith(needle):
                ranked[0].append(a)
            elif a["l_slug"].startswith(needle):
                ranked[1].append(a)
            elif needle in a["l_name"] or needle in a["l_slug"]:
                ranked[2].append(a)
            elif any(needle in value.lower() for _, value in a["tagset"]):
                ranked[3].append(a)
        out: list[dict[str, Any]] = [
            {
                "kind": "agent",
                "slug": a["slug"],
                "name": a["summary"]["name"],
                "entity_kind": a["summary"]["entity_kind"],
                "description": a["summary"]["description"],
                "agent_score": a["summary"]["score"]["agent_score"],
            }
            for a in [a for group in ranked for a in group][:agent_limit]
        ]
        tags = [
            {"kind": "tag", "tag_kind": kind, "tag_value": f["value"], "count": f["count"]}
            for kind, facets in self.snapshot.core["facets"].items()
            for f in facets
            if needle in f["value"].lower()
        ]
        tags.sort(key=lambda t: -t["count"])
        return out + tags[:tag_limit]

    async def facet_counts(self) -> dict[str, list[dict[str, Any]]]:
        facets: dict[str, list[dict[str, Any]]] = self.snapshot.core["facets"]
        return facets

    async def list_tags(self) -> list[dict[str, Any]]:
        tags: list[dict[str, Any]] = self.snapshot.core["tags"]
        return tags

    # ------------------------------------------------------------ indexes

    @staticmethod
    def _index_summary(i: dict[str, Any]) -> dict[str, Any]:
        keys = ("id", "slug", "name", "methodology_md", "rebalance_frequency", "composite_value")
        return {**{k: i[k] for k in keys}, "members_count": len(i["members"])}

    async def list_indexes(self) -> list[dict[str, Any]]:
        return [self._index_summary(i) for _, i in sorted(self.snapshot.indexes.items())]

    async def get_index_detail(self, slug: str) -> dict[str, Any] | None:
        i = self.snapshot.indexes.get(slug)
        if i is None:
            return None
        members = sorted(
            (m for m in i["members"] if m["agent_id"] in self.snapshot.by_id),
            key=lambda m: _score_key(self.snapshot.by_id[m["agent_id"]]),
        )
        return {
            **self._index_summary(i),
            "last_rebalance_at": i["last_rebalance_at"],
            "constituents": [
                {
                    "agent": self.snapshot.by_id[m["agent_id"]]["summary"],
                    "weight": m["weight"],
                    "added_at": m["added_at"],
                }
                for m in members
            ],
        }

    def _index_points(self, i: dict[str, Any], since: datetime) -> list[dict[str, Any]]:
        start = since.timestamp()
        return [
            {"captured_at": datetime.fromtimestamp(t, UTC), "composite_value": v}
            for t, v in i["history"]
            if t >= start
        ]

    async def index_history(
        self, *, slug: str, since: datetime, limit: int
    ) -> list[dict[str, Any]]:
        i = self.snapshot.indexes.get(slug)
        return self._index_points(i, since)[-limit:] if i else []

    async def index_history_all(self, *, since: datetime) -> dict[str, list[dict[str, Any]]]:
        found = {s: self._index_points(i, since) for s, i in sorted(self.snapshot.indexes.items())}
        return {slug: points for slug, points in found.items() if points}

    async def index_rebalances(self, *, slug: str, limit: int) -> list[dict[str, Any]]:
        i = self.snapshot.indexes.get(slug)
        return i["rebalances"][:limit] if i else []

    # ------------------------------------------------------------ movers, news

    async def movers(
        self,
        *,
        window: str,
        limit: int,
        capability: str | None = None,
        deployment: str | None = None,
        entity_kind: str | None = None,
        direction: str | None = None,
    ) -> list[dict[str, Any]]:
        """Largest score changes over the window. ``base`` is the score at
        its start; 0 means "no readings yet" and is not a real start."""
        out: list[dict[str, Any]] = []
        for a in self.snapshot.sorted["score"]:
            now = a["summary"]["score"]["agent_score"]
            base = a["base"].get(window)
            if now is None or not base or base <= 0:
                continue
            if entity_kind and a["summary"]["entity_kind"] != entity_kind:
                continue
            if capability and ("capability", capability) not in a["tagset"]:
                continue
            if deployment and ("deployment", deployment) not in a["tagset"]:
                continue
            if (direction == "up" and now <= base) or (direction == "down" and now >= base):
                continue
            out.append(
                {
                    "agent": a["summary"],
                    "delta": now - base,
                    "score_now": now,
                    "score_at_window_start": base,
                }
            )
        out.sort(key=lambda m: -abs(m["delta"]))
        return out[:limit]

    async def recent_admissions(
        self, *, limit: int, entity_kind: str | None = None
    ) -> list[dict[str, Any]]:
        found: Iterable[Agent] = self.snapshot.sorted["discovered"]
        if entity_kind:
            found = (a for a in found if a["summary"]["entity_kind"] == entity_kind)
        return [a["summary"] for a, _ in zip(found, range(limit), strict=False)]

    async def list_events(
        self, *, kind: str | None, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        """The snapshot keeps the newest few hundred events of each kind,
        and ``total`` counts those, so paging ends where the data does."""
        events: dict[str, list[dict[str, Any]]] = self.snapshot.core["events"]
        found = events.get(kind or "", [])
        return found[offset : offset + limit], len(found)

    # ------------------------------------------------------------ sectors

    async def sectors(self, *, kind: str, window: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = self.snapshot.core["sectors"].get(f"{kind}|{window}", [])
        return rows

    async def sector_history(self, *, kind: str, value: str, window: str) -> list[dict[str, Any]]:
        points = self.snapshot.core["sector_history"].get(f"{kind}|{value}|{window}", [])
        return [
            {"captured_at": datetime.fromtimestamp(t, UTC), "avg_score": s, "agents": n}
            for t, s, n in points
        ]

    async def sectors_top(
        self, *, kind: str, top: int, entity_kind: str | None
    ) -> list[dict[str, Any]]:
        out = []
        by_value: dict[str, list[Agent]] = {}
        for a in self.snapshot.sorted["score"]:
            if entity_kind and a["summary"]["entity_kind"] != entity_kind:
                continue
            for k, value in a["tagset"]:
                if k == kind:
                    by_value.setdefault(value, []).append(a)
        names = {(t["kind"], t["value"]): t["display_name"] for t in self.snapshot.core["tags"]}
        score_keys = (
            "agent_score", "adoption", "quality", "momentum", "community",
            "efficiency", "score_24h_ago", "delta_24h",
        )
        agent_keys = ("id", "slug", "name", "entity_kind", "homepage_url", "github_repo")
        for value in sorted(by_value):
            out.append(
                {
                    "value": value,
                    "display_name": names.get((kind, value), value),
                    "agents": [
                        {
                            **{k: a["summary"][k] for k in agent_keys},
                            "score": {k: a["summary"]["score"][k] for k in score_keys},
                        }
                        for a in by_value[value][:top]
                    ],
                }
            )
        return out

    async def admin_status(self) -> dict[str, Any]:
        status: dict[str, Any] = self.snapshot.core["admin"]
        return {**status, "snapshot_built_at": self.snapshot.built_at}


# ------------------------------------------------------------------ loading


def unpack_embeddings(raw: bytes | None) -> tuple[list[str], Any] | None:
    """Ids as fixed 36-byte text, then their unit vectors as float32."""
    if not raw:
        return None
    count = int.from_bytes(raw[:4], "big")
    if count == 0:
        return None
    ids_end = 4 + 36 * count
    ids = raw[4:ids_end].decode()
    matrix = np.frombuffer(raw[ids_end:], dtype=np.float32).reshape(count, -1)
    return [ids[i * 36 : (i + 1) * 36] for i in range(count)], matrix


async def load_reader(redis_client: Any) -> ModelReader | None:
    raw, embeddings = await redis_client.mget(store.CORE, store.EMBEDDINGS)
    if raw is None:
        return None

    def parse() -> Snapshot:
        return Snapshot(store.unpack(raw), unpack_embeddings(embeddings))

    # Off the event loop: it takes a moment, and requests are being served.
    return ModelReader(await asyncio.to_thread(parse), redis_client)


_reader: ModelReader | None = None


def current_reader() -> ModelReader | None:
    return _reader


def set_reader(reader: ModelReader | None) -> None:
    global _reader
    _reader = reader


async def refresh_once(redis_client: Any) -> bool:
    """Load the newest build if it isn't the one in use. If Redis is empty
    or unreachable, keep serving what we have."""
    version = await redis_client.get(store.VERSION)
    if version is None or (_reader is not None and _reader.snapshot.version == version.decode()):
        return False
    reader = await load_reader(redis_client)
    if reader is None:
        return False
    set_reader(reader)
    log.info("serving snapshot %s", reader.snapshot.version)
    return True


async def keep_fresh(redis_client: Any) -> None:
    while True:
        try:
            await refresh_once(redis_client)
        except Exception as e:  # noqa: BLE001
            log.warning("snapshot refresh failed: %s", e)
        await asyncio.sleep(POLL_SECONDS)
