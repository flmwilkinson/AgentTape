"""The saved copy of the site that every visitor reads.

Neon bills for the time the database is awake, and one query keeps it
awake for five minutes. So visitors never reach it. After each update
(``ingestion.update`` wakes the database, ``scoring.cycle`` recomputes the
scores and sets ``cycle:scored``) this module reads everything the API
serves, once, while the database is awake anyway. It keeps the result in
memory and in Redis, and every request is answered from there until the
next update.

``build`` takes a fixed number of queries for everything except charts.
An agent's charts (signals, score history, benchmarks) are read in
batches of ``CHART_BATCH`` agents: those someone has looked at since the
last update, any not saved yet, and enough others that every copy is less
than about a day old. The end of a score chart is always the current
score.

Without ``start`` (tests, scripts) the routes query the database.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import zlib
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from uuid import UUID

import numpy as np
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agenttape_api import queries
from agenttape_api.queries import AGENT_COLS, SCORE_COLS, WINDOWS

log = logging.getLogger(__name__)

SITE = "saved:site"
CHARTS = "saved:charts"
VECTORS = "saved:vectors"
POLL_SECONDS = 2  # reads Redis only; the database is awake while we wait

CHART_BATCH = 100
CHART_MIN_AGE = timedelta(minutes=55)  # history gains a point an hour
CHART_MAX_AGE = timedelta(hours=20)
CHARTS_PER_UPDATE = 400
SLOW_PARTS_MAX_AGE = timedelta(hours=6)
EVENTS_KEPT = 2000

DAYS = {"1h": 1 / 24, "1d": 1, "7d": 7, "30d": 30, "90d": 90}
SECTOR_KINDS = ("capability", "deployment", "maturity", "domain", "license")

# Fields of schemas.AgentDetail that schemas.AgentSummary doesn't have.
DETAIL_ONLY = frozenset(
    {
        "hf_org",
        "hf_model_ids",
        "package_names",
        "arxiv_ids",
        "eligibility_status",
        "eligibility_score",
        "eligibility_reasons",
        "manipulation_flags",
        "retention",
        "openrouter_rank",
    }
)

Json = dict[str, Any]


# ------------------------------------------------------------- the copy


class Site:
    """One saved copy, with the lookups the routes need."""

    def __init__(self, data: Json, vectors: dict[str, bytes] | None = None) -> None:
        self.data = data
        self.at = datetime.fromisoformat(data["at"])
        self.details: dict[str, Json] = {a["slug"]: a for a in data["agents"]}
        summaries = [
            {k: v for k, v in a.items() if k not in DETAIL_ONLY} for a in data["agents"]
        ]
        self.by_id: dict[str, Json] = {a["id"]: a for a in summaries}
        # Best first, ties by slug, unrated last.
        self.admitted = sorted(
            (
                a
                for a in summaries
                if self.details[a["slug"]]["eligibility_status"] == "admitted"
            ),
            key=lambda a: (-_score(a), a["slug"]),
        )
        self.tags_of: dict[str, set[tuple[str, str]]] = {
            a["slug"]: {(t["kind"], t["value"]) for t in a["tags"]} for a in self.admitted
        }
        have = [a for a in self.admitted if a["id"] in (vectors or {})]
        self._vector_agents = have
        self._vector_row = {a["slug"]: i for i, a in enumerate(have)}
        self._matrix = (
            np.stack([np.frombuffer((vectors or {})[a["id"]], dtype=np.float32) for a in have])
            if have
            else None
        )

    # ---- agents

    def agent(self, slug: str) -> Json:
        found = self.details.get(slug)
        if found is None:
            raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
        return found

    def _tagged(self, agents: Iterable[Json], kind: str, value: str | None) -> list[Json]:
        if not value:
            return list(agents)
        return [a for a in agents if (kind, value) in self.tags_of[a["slug"]]]

    def list_agents(
        self,
        *,
        q: str | None = None,
        tag_kind: str | None = None,
        tag_value: str | None = None,
        entity_kind: str | None = None,
        sort: str = "score",
        limit: int,
        offset: int = 0,
    ) -> tuple[list[Json], int]:
        found = self.admitted
        if entity_kind:
            found = [a for a in found if a["entity_kind"] == entity_kind]
        if tag_kind and tag_value:
            found = self._tagged(found, tag_kind, tag_value)
        if q:
            found = [a for a in found if _match_rank(a, q)]
        if sort == "discovered":
            found = sorted(found, key=lambda a: a["slug"])
            found.sort(key=lambda a: a["discovered_at"], reverse=True)
        elif sort == "name":
            found = sorted(found, key=lambda a: (a["name"], a["slug"]))
        return found[offset : offset + limit], len(found)

    def text_search(
        self, *, q: str, limit: int, tag_kind: str | None = None, tag_value: str | None = None
    ) -> list[Json]:
        pool = (
            self._tagged(self.admitted, tag_kind, tag_value)
            if tag_kind and tag_value
            else self.admitted
        )
        hits = [(rank, a) for a in pool if (rank := _match_rank(a, q))]
        hits.sort(key=lambda h: h[0])  # stable, so best score first within a rank
        return [{"agent": a, "similarity": None} for _, a in hits[:limit]]

    def suggest(self, *, q: str, limit: int) -> list[Json]:
        """Agents by name or tag, then the most used matching tags."""
        needle = q.lower()
        tag_limit = max(1, min(2, limit // 4))
        hits: list[tuple[int, Json]] = []
        for a in self.admitted:
            rank = _match_rank(a, q)
            if rank == 5:  # description only
                rank = 0
            if not rank and any(needle in v.lower() for _, v in self.tags_of[a["slug"]]):
                rank = 5
            if rank:
                hits.append((3 if rank == 4 else rank, a))
        hits.sort(key=lambda h: h[0])
        agents = [
            {
                "kind": "agent",
                "slug": a["slug"],
                "name": a["name"],
                "entity_kind": a["entity_kind"],
                "description": a["description"],
                "agent_score": a["score"]["agent_score"],
            }
            for _, a in hits[: max(1, limit - tag_limit)]
        ]
        tags = [
            (f["count"], kind, f["value"])
            for kind, facets in self.facets().items()
            for f in facets
            if needle in f["value"].lower()
        ]
        tags.sort(key=lambda t: (-t[0], t[1], t[2]))
        return agents + [
            {"kind": "tag", "tag_kind": k, "tag_value": v, "count": n}
            for n, k, v in tags[:tag_limit]
        ]

    def facets(self) -> dict[str, list[Json]]:
        counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for tags in self.tags_of.values():
            for kind, value in tags:
                counts[kind][value] += 1
        return {
            kind: [
                {"value": v, "count": n}
                for v, n in sorted(counts[kind].items(), key=lambda x: (-x[1], x[0]))
            ]
            for kind in sorted(counts)
        }

    # ---- meaning-based lookups

    def _nearest(self, vector: Any, limit: int, skip: int | None = None) -> list[Json]:
        if self._matrix is None or not limit:
            return []
        norms = np.linalg.norm(self._matrix, axis=1) * np.linalg.norm(vector)
        similarity = (self._matrix @ vector) / np.where(norms == 0, 1, norms)
        order = [int(i) for i in np.argsort(-similarity) if i != skip][:limit]
        return [
            {
                "agent": self._vector_agents[i],
                "similarity": max(0.0, min(1.0, float(similarity[i]))),
            }
            for i in order
        ]

    def vibe_search(self, *, embedding: list[float], limit: int) -> list[Json]:
        return self._nearest(np.asarray(embedding, dtype=np.float32), limit)

    def similar(self, slug: str, limit: int) -> list[Json]:
        row = self._vector_row.get(self.agent(slug)["slug"])
        if row is None or self._matrix is None:
            return []
        return self._nearest(self._matrix[row], limit, skip=row)

    # ---- boards

    def movers(
        self,
        *,
        window: str,
        limit: int,
        capability: str | None = None,
        deployment: str | None = None,
        entity_kind: str | None = None,
    ) -> list[Json]:
        found = self._tagged(self.admitted, "capability", capability)
        found = self._tagged(found, "deployment", deployment)
        starts = self.data["past_scores"][window]
        moves = []
        for a in found:
            if entity_kind and a["entity_kind"] != entity_kind:
                continue
            past, first = starts.get(a["id"], (None, None))
            start = past if past is not None else first
            now = a["score"]["agent_score"]
            # A start of 0 means "no readings yet", not a score.
            if now is None or not start or start <= 0:
                continue
            moves.append(
                {"agent": a, "delta": now - start, "score_now": now, "score_at_window_start": start}
            )
        moves.sort(key=lambda m: -abs(m["delta"]))
        return moves[:limit]

    def sectors(self, *, kind: str, window: str, verdict: Callable[[float | None], str]) -> list[Json]:
        past = self.data["past_scores"][window]
        names: dict[str, str] = {}
        members: dict[str, list[Json]] = defaultdict(list)
        for a in self.admitted:
            for t in a["tags"]:
                if t["kind"] == kind:
                    names[t["value"]] = t["display_name"]
                    members[t["value"]].append(a)
        out: list[Json] = []
        for value, agents in members.items():
            now = _mean(a["score"]["agent_score"] for a in agents)
            then = _mean(past.get(a["id"], (None, None))[0] for a in agents)
            delta = now - then if now is not None and then is not None else None
            out.append(
                {
                    "value": value,
                    "display_name": names[value],
                    "members": len(agents),
                    "avg_now": now,
                    "avg_then": then,
                    "delta": delta,
                    "verdict": verdict(delta),
                }
            )
        out.sort(key=lambda s: (s["avg_now"] is None, -(s["avg_now"] or 0), s["value"]))
        return out

    def sectors_top(self, *, kind: str, top: int, entity_kind: str | None) -> list[Json]:
        groups: dict[str, Json] = {}
        for a in self.admitted:
            if entity_kind and a["entity_kind"] != entity_kind:
                continue
            for t in a["tags"]:
                if t["kind"] != kind:
                    continue
                group = groups.setdefault(
                    t["value"],
                    {"value": t["value"], "display_name": t["display_name"], "agents": []},
                )
                if len(group["agents"]) < top:
                    group["agents"].append(
                        {
                            **{
                                k: a[k]
                                for k in (
                                    "id", "slug", "name", "entity_kind",
                                    "homepage_url", "github_repo",
                                )
                            },
                            "score": {
                                k: a["score"][k]
                                for k in (
                                    "agent_score", "adoption", "quality", "momentum",
                                    "community", "efficiency", "score_24h_ago", "delta_24h",
                                )
                            },
                        }
                    )
        return [groups[v] for v in sorted(groups)]

    def sector_history(self, *, kind: str, value: str, window: str) -> list[Json]:
        bucket = window if window in ("1d", "7d") else "daily"
        points = self.data["sector_history"][bucket].get(f"{kind}|{value}", [])
        since = _since_ms(window, self.at)
        return [
            {"captured_at": _iso(ms), "avg_score": avg, "agents": n}
            for ms, avg, n in points
            if ms >= since
        ]

    # ---- indexes, events, tags

    def index(self, slug: str) -> Json:
        for i in self.data["indexes"]:
            if i["slug"] == slug:
                members = self.data["index_members"].get(slug, [])
                constituents = [
                    {"agent": self.by_id[aid], "weight": w, "added_at": added}
                    for aid, w, added in members
                    if aid in self.by_id
                ]
                constituents.sort(key=lambda c: -_score(c["agent"]))
                runs = self.data["rebalances"].get(slug, [])
                return {
                    **i,
                    "constituents": constituents,
                    "last_rebalance_at": runs[0]["run_at"] if runs else None,
                }
        raise HTTPException(status_code=404, detail=f"index {slug!r} not found")

    def index_history(self, slug: str, window: str, limit: int | None = None) -> list[Json]:
        since = _since_ms(window, self.at)
        points = [p for p in self.data["index_history"].get(slug, []) if p[0] >= since]
        if limit is not None:
            points = points[-limit:]
        return [{"captured_at": _iso(ms), "composite_value": v} for ms, v in points]

    def index_histories(self, window: str) -> dict[str, list[Json]]:
        found = {s: self.index_history(s, window) for s in sorted(self.data["index_history"])}
        return {s: points for s, points in found.items() if points}

    def events(self, *, kind: str | None, limit: int, offset: int) -> tuple[list[Json], int]:
        found = [e for e in self.data["events"] if kind is None or e["kind"] == kind]
        return found[offset : offset + limit], len(found)


def _score(a: Json) -> float:
    score = a["score"]["agent_score"]
    return -1.0 if score is None else float(score)


def _mean(values: Iterable[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def _match_rank(a: Json, q: str) -> int:
    """1 name starts with q, 2 slug starts, 3 name has it, 4 slug, 5 description."""
    needle = q.lower()
    name, slug = a["name"].lower(), a["slug"].lower()
    if name.startswith(needle):
        return 1
    if slug.startswith(needle):
        return 2
    if needle in name:
        return 3
    if needle in slug:
        return 4
    return 5 if needle in (a["description"] or "").lower() else 0


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat()


def _ms(at: datetime) -> int:
    return round(at.timestamp() * 1000)


def _since_ms(window: str, now: datetime) -> int:
    return 0 if window == "all" else _ms(now - timedelta(days=DAYS[window]))


# --------------------------------------------------------------- charts


class Charts:
    """One agent's saved chart data, cut to a window when read."""

    def __init__(self, data: Json, agent: Json, now: datetime) -> None:
        self.data, self.agent, self.now = data, agent, now

    def signals(self, *, sources: list[str] | None, window: str, limit: int) -> list[Json]:
        since = _since_ms(window, self.now)
        out = []
        for source, points in self.data["signals"].items():
            if limit <= 0 or (sources and source not in sources):
                continue
            points = [p for p in points if p[0] >= since][:limit]
            limit -= len(points)
            if points:
                out.append(
                    {
                        "source": source,
                        "points": [{"captured_at": _iso(ms), "value": v} for ms, v in points],
                    }
                )
        return out

    def score_history(self, *, window: str, limit: int) -> list[Json]:
        keys = ("agent_score", *queries.PILLARS)
        since = _since_ms(window, self.now)
        points = list(self.data["scores"])
        score = self.agent["score"]
        if score["computed_at"] and score["agent_score"] is not None:
            at = _ms(datetime.fromisoformat(score["computed_at"]))
            if not points or at > points[-1][0]:
                points.append([at, *(score[k] for k in keys)])
        points = [p for p in points if p[0] >= since][-limit:]
        return [
            {"captured_at": _iso(p[0]), **dict(zip(keys, p[1:], strict=True))} for p in points
        ]

    def benchmarks(self) -> list[Json]:
        return list(self.data["benchmarks"])


EMPTY_CHARTS: Json = {"signals": {}, "scores": [], "benchmarks": []}


# ---------------------------------------------------------------- build


async def _rows(session: AsyncSession, sql: str, **params: Any) -> list[Any]:
    return list((await session.execute(text(sql), params)).all())


async def _load_agents(session: AsyncSession, now: datetime) -> list[Json]:
    rows = await _rows(
        session,
        f"""
        SELECT {AGENT_COLS}, {SCORE_COLS},
               a.hf_org, a.hf_model_ids, a.package_names, a.arxiv_ids,
               a.eligibility_status, a.eligibility_score,
               a.eligibility_reasons, a.manipulation_flags,
               (
                   SELECT s.agent_score FROM scores s
                   WHERE s.agent_id = a.id AND s.computed_at <= now() - interval '24 hours'
                   ORDER BY s.computed_at DESC LIMIT 1
               ) AS score_24h_ago,
               CASE WHEN a.discovered_at <= now() - interval '60 days' THEN (
                   SELECT s.agent_score FROM scores s
                   WHERE s.agent_id = a.id
                     AND s.computed_at >= a.discovered_at + interval '30 days'
                   ORDER BY s.computed_at ASC LIMIT 1
               ) END AS score_at_30d,
               CASE WHEN a.entity_kind = 'foundation_model' THEN (
                   SELECT dc.raw_payload FROM discovery_candidates dc
                   WHERE dc.promoted_to_agent_id = a.id
                   ORDER BY dc.found_at DESC LIMIT 1
               ) END AS raw_payload,
               (
                   SELECT json_agg(json_build_object(
                              'kind', t.kind, 'value', t.value, 'display_name', t.display_name
                          ) ORDER BY t.kind, t.value)
                   FROM agent_tags at_ JOIN tags t ON t.id = at_.tag_id
                   WHERE at_.agent_id = a.id
               ) AS tags_json
        FROM agents a
        LEFT JOIN current_scores cs ON cs.agent_id = a.id
        """,
    )
    traffic = await _rows(
        session,
        """
        SELECT l.agent_id, l.value::float8 AS value
        FROM latest_signals l JOIN agents a ON a.id = l.agent_id
        WHERE l.source = 'openrouter_token_volume_30d'
          AND l.captured_at > now() - interval '7 days'
          AND a.eligibility_status = 'admitted' AND a.entity_kind = 'foundation_model'
        ORDER BY l.value DESC
        """,
    )
    traffic_rank = {
        r.agent_id: {"rank": n, "total": len(traffic), "tokens_30d": r.value}
        for n, r in enumerate(traffic, start=1)
        if len(traffic) >= 2
    }
    agents = []
    for r in rows:
        a = queries._row_to_agent_summary(r)
        a.update(
            tags=r.tags_json or [],
            hf_org=r.hf_org,
            hf_model_ids=r.hf_model_ids,
            package_names=r.package_names,
            arxiv_ids=r.arxiv_ids,
            eligibility_status=r.eligibility_status,
            eligibility_score=(
                float(r.eligibility_score) if r.eligibility_score is not None else None
            ),
            eligibility_reasons=r.eligibility_reasons,
            manipulation_flags=r.manipulation_flags,
            retention=queries.retention_badge(
                r.discovered_at, r.agent_score, r.score_at_30d, now
            ),
            openrouter_rank=traffic_rank.get(r.id),
        )
        agents.append(a)
    _add_ranks([a for a in agents if a["eligibility_status"] == "admitted"])
    return agents


def _add_ranks(admitted: list[Json]) -> None:
    """Rank within entity_kind now and 24 hours ago (queries.RANKS_JOIN)."""
    for key, field in (("agent_score", "rank_now"), ("score_24h_ago", "rank_24h_ago")):
        counts: dict[str, int] = defaultdict(int)
        for a in sorted(
            admitted,
            key=lambda a: (a["score"][key] is None, -(a["score"][key] or 0), a["slug"]),
        ):
            counts[a["entity_kind"]] += 1
            if key == "agent_score" or a["score"][key] is not None:
                a["score"][field] = counts[a["entity_kind"]]
    for a in admitted:
        now, then = a["score"]["rank_now"], a["score"]["rank_24h_ago"]
        a["score"]["rank_delta_24h"] = then - now if then is not None else None


async def _load_past_scores(session: AsyncSession, now: datetime) -> Json:
    """Per window: each agent's score at the start, else its first inside."""
    out: Json = {}
    for window, length in WINDOWS.items():
        rows = await _rows(
            session,
            """
            SELECT a.id, past.score::float8 AS past,
                   CASE WHEN past.score IS NULL THEN (
                       SELECT s.agent_score FROM scores s
                       WHERE s.agent_id = a.id AND s.computed_at > :since
                       ORDER BY s.computed_at ASC LIMIT 1
                   ) END::float8 AS first
            FROM agents a
            LEFT JOIN LATERAL (
                SELECT s.agent_score AS score FROM scores s
                WHERE s.agent_id = a.id AND s.computed_at <= :since
                ORDER BY s.computed_at DESC LIMIT 1
            ) past ON true
            WHERE a.eligibility_status = 'admitted'
            """,
            since=now - length,
        )
        out[window] = {str(r.id): [r.past, r.first] for r in rows}
    return out


async def _load_sector_history(session: AsyncSession, bucket: str, since: datetime) -> Json:
    expression = {
        "1d": "to_timestamp(floor(extract(epoch from s.computed_at) / 300) * 300)",
        "7d": "date_trunc('hour', s.computed_at)",
        "daily": "date_trunc('day', s.computed_at)",
    }[bucket]
    rows = await _rows(
        session,
        f"""
        SELECT t.kind::text AS kind, t.value, {expression} AS bucket,
               AVG(s.agent_score)::float8 AS avg_score,
               COUNT(DISTINCT s.agent_id) AS agents
        FROM scores s
        JOIN agents a ON a.id = s.agent_id AND a.eligibility_status = 'admitted'
        JOIN agent_tags at_ ON at_.agent_id = a.id
        JOIN tags t ON t.id = at_.tag_id
        WHERE s.computed_at >= :since AND t.kind::text = ANY(:kinds)
        GROUP BY 1, 2, 3 ORDER BY 3
        """,
        since=since,
        kinds=list(SECTOR_KINDS),
    )
    out: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        out[f"{r.kind}|{r.value}"].append([_ms(r.bucket), r.avg_score, int(r.agents)])
    return dict(out)


async def _load_index_history(session: AsyncSession, old: Json | None) -> Json:
    """Every snapshot, or only those since the last copy added to it."""
    last = max((p[-1][0] for p in (old or {}).values() if p), default=0)
    rows = await _rows(
        session,
        """
        SELECT i.slug, s.captured_at, s.composite_value::float8 AS value
        FROM index_snapshots s JOIN indexes i ON i.id = s.index_id
        WHERE s.captured_at > :since ORDER BY s.captured_at
        """,
        since=datetime.fromtimestamp(last / 1000, UTC) + timedelta(milliseconds=1),
    )
    out: dict[str, list[Any]] = defaultdict(list, {k: list(v) for k, v in (old or {}).items()})
    for r in rows:
        out[r.slug].append([_ms(r.captured_at), r.value])
    return dict(out)


async def _load_charts(session: AsyncSession, ids: list[UUID]) -> dict[UUID, Json]:
    out: dict[UUID, Json] = {i: {"signals": {}, "scores": [], "benchmarks": []} for i in ids}
    for r in await _rows(
        session,
        """
        SELECT agent_id, source::text AS source,
               array_agg(round(extract(epoch FROM captured_at) * 1000)::int8
                         ORDER BY captured_at) AS at,
               array_agg(value::float8 ORDER BY captured_at) AS value
        FROM signals WHERE agent_id = ANY(:ids)
        GROUP BY agent_id, signals.source ORDER BY signals.source
        """,
        ids=ids,
    ):
        out[r.agent_id]["signals"][r.source] = list(zip(r.at, r.value, strict=True))
    arrays = ", ".join(
        f"array_agg({c}::float8 ORDER BY computed_at) AS {c}"
        for c in ("agent_score", *queries.PILLARS)
    )
    for r in await _rows(
        session,
        f"""
        SELECT agent_id,
               array_agg(round(extract(epoch FROM computed_at) * 1000)::int8
                         ORDER BY computed_at) AS at, {arrays}
        FROM scores WHERE agent_id = ANY(:ids) GROUP BY 1
        """,
        ids=ids,
    ):
        columns = [getattr(r, c) for c in ("agent_score", *queries.PILLARS)]
        out[r.agent_id]["scores"] = list(zip(r.at, *columns, strict=True))
    for r in await _rows(
        session,
        """
        SELECT DISTINCT ON (br.agent_id, b.name)
               br.agent_id, b.id AS benchmark_id, b.name AS benchmark_name,
               br.captured_at, br.score::float8 AS score, b.max_score::float8 AS max_score
        FROM benchmark_results br JOIN benchmarks b ON b.id = br.benchmark_id
        WHERE br.agent_id = ANY(:ids)
        ORDER BY br.agent_id, b.name, br.captured_at DESC
        """,
        ids=ids,
    ):
        row = dict(r._mapping)
        out[row.pop("agent_id")]["benchmarks"].append(row)
    return out


def _pack(data: Any) -> bytes:
    return zlib.compress(json.dumps(data, default=_plain).encode(), 1)


def _unpack(raw: bytes) -> Any:
    return json.loads(zlib.decompress(raw))


def _plain(value: Any) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value)


async def build(
    session: AsyncSession, store: Any, previous: Site | None, wanted: set[str]
) -> Site:
    """Read everything the site shows and save it."""
    now = datetime.now(UTC)
    old = previous.data if previous else {}
    slow_at = old.get("slow_at")
    slow_due = not slow_at or datetime.fromisoformat(slow_at) < now - SLOW_PARTS_MAX_AGE
    agents = await _load_agents(session, now)
    indexes = await queries.list_indexes(session)
    members: dict[str, list[Any]] = defaultdict(list)
    for r in await _rows(
        session,
        """
        SELECT i.slug, im.agent_id, im.weight::float8 AS weight, im.added_at
        FROM index_members im JOIN indexes i ON i.id = im.index_id
        WHERE im.removed_at IS NULL
        """,
    ):
        members[r.slug].append([r.agent_id, r.weight, r.added_at])
    events, _ = await queries.list_events(session, kind=None, limit=EVENTS_KEPT, offset=0)
    data: Json = {
        "at": now,
        "slow_at": now if slow_due else slow_at,
        "agents": agents,
        "past_scores": await _load_past_scores(session, now),
        "indexes": indexes,
        "index_members": members,
        "index_history": await _load_index_history(
            session, None if slow_due else old["index_history"]
        ),
        "rebalances": {
            i["slug"]: await queries.index_rebalances(session, slug=i["slug"], limit=200)
            for i in indexes
        }
        if slow_due or _new_rebalance(events, old["at"])
        else old["rebalances"],
        "sector_history": {
            "1d": await _load_sector_history(session, "1d", now - timedelta(days=1)),
            "7d": await _load_sector_history(session, "7d", now - timedelta(days=7)),
            "daily": await _load_sector_history(session, "daily", datetime(2024, 1, 1, tzinfo=UTC))
            if slow_due
            else old["sector_history"]["daily"],
        },
        "events": events,
        "tags": await queries.list_tags(session),
        "charts_at": await _save_charts(session, store, agents, old.get("charts_at", {}), wanted, now),
    }
    vectors = await _save_vectors(session, store, agents)
    packed = await asyncio.to_thread(_pack, data)
    await store.set(SITE, packed)
    # Read back what was saved, so a restart serves exactly the same.
    return Site(await asyncio.to_thread(_unpack, packed), vectors)


def _new_rebalance(events: list[Json], since: str) -> bool:
    at = datetime.fromisoformat(since)
    return any(e["kind"] == "index_rebalanced" and e["created_at"] > at for e in events)


async def _save_charts(
    session: AsyncSession,
    store: Any,
    agents: list[Json],
    saved_at: dict[str, str],
    wanted: set[str],
    now: datetime,
) -> dict[str, str]:
    """Refresh the charts that need it; return when each was last read."""
    ids = {a["slug"]: a["id"] for a in agents}
    done = {slug: at for slug, at in saved_at.items() if slug in ids}
    missing = [s for s in ids if s not in done]
    hour_ago = (now - CHART_MIN_AGE).isoformat()
    day_ago = (now - CHART_MAX_AGE).isoformat()
    due = [s for s in done if done[s] < (hour_ago if s in wanted else day_ago)]
    due.sort(key=lambda s: (s not in wanted, done[s]))
    todo = missing + due[:CHARTS_PER_UPDATE]
    for i in range(0, len(todo), CHART_BATCH):
        batch = todo[i : i + CHART_BATCH]
        charts = await _load_charts(session, [ids[s] for s in batch])
        await store.hset(CHARTS, mapping={s: _pack(charts[ids[s]]) for s in batch})
        done.update(dict.fromkeys(batch, now.isoformat()))
    return done


async def _read_vectors(store: Any) -> dict[str, bytes]:
    return {_text(k) or "": v for k, v in (await store.hgetall(VECTORS)).items()}


async def _save_vectors(
    session: AsyncSession, store: Any, agents: list[Json]
) -> dict[str, bytes]:
    """Embeddings for vibe search and similar agents. Each is read once."""
    known = await _read_vectors(store)
    new = [a["id"] for a in agents if str(a["id"]) not in known]
    found: dict[str, bytes] = {}
    for r in await _rows(
        session,
        "SELECT id, embedding::text AS v FROM agents WHERE id = ANY(:ids) AND embedding IS NOT NULL",
        ids=new,
    ):
        found[str(r.id)] = np.array(json.loads(r.v), dtype=np.float32).tobytes()
    if found:
        await store.hset(VECTORS, mapping=found)
    return known | found


def _text(value: bytes | str | None) -> str | None:
    return value.decode() if isinstance(value, bytes) else value


# --------------------------------------------------------------- serving


class _State:
    on = False
    site: Site | None = None
    store: Any = None
    wanted: ClassVar[set[str]] = set()


def site() -> Site | None:
    """The copy to answer from, or None when this process has no copy at
    all and should query the database (tests, scripts)."""
    if _State.on and _State.site is None:
        raise HTTPException(
            status_code=503,
            detail="starting up; the first copy of the site is being made",
            headers={"Retry-After": "60"},
        )
    return _State.site if _State.on else None


async def charts(copy: Site, slug: str) -> Charts:
    agent = copy.agent(slug)
    _State.wanted.add(slug)
    raw = await _State.store.hget(CHARTS, slug)
    return Charts(_unpack(raw) if raw else EMPTY_CHARTS, agent, datetime.now(UTC))


async def run_forever(store: Any, sessions: Callable[[], Any]) -> None:
    """Serve the last copy, and make a new one after each update."""
    _State.on, _State.store = True, store
    tried: str | None = None
    while True:
        try:
            if _State.site is None and (raw := await store.get(SITE)):
                _State.site = Site(_unpack(raw), await _read_vectors(store))
            scored = _text(await store.get("cycle:scored"))
            made = _State.site.at.isoformat() if _State.site else None
            # Once per update, even if it fails: retrying in a loop would
            # keep the database awake. The old copy stays up.
            if (scored and scored != tried and (made is None or made < scored)) or (
                made is None and tried is None
            ):
                tried = scored or "first"
                await refresh(store, sessions)
        except Exception:  # noqa: BLE001
            log.exception("saved copy not refreshed; waiting for the next update")
        await asyncio.sleep(POLL_SECONDS)


async def refresh(store: Any, sessions: Callable[[], Any]) -> None:
    started = time.monotonic()
    wanted, _State.wanted = _State.wanted, set()
    async with sessions() as session:
        _State.site = await build(session, store, _State.site, wanted)
    await store.set("cycle:saved", datetime.now(UTC).isoformat())
    log.info(
        "saved copy: %d agents in %.1fs", len(_State.site.details), time.monotonic() - started
    )
