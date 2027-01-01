"""Builds the website's read data from Postgres.

Runs inside the hourly database window. Per-agent series live in Redis
between builds, so an hourly build only reads rows added since the last
one; a full build (once a day, or when Redis is empty) rereads
everything, which also picks up rows that were deleted or corrected.
"""
from __future__ import annotations

import logging
import time
import uuid
from bisect import bisect_right
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agenttape_api import queries
from agenttape_api.snapshot import store
from agenttape_api.snapshot.model import unpack_embeddings

log = logging.getLogger(__name__)

DAY = 86400
# A slow collector can stamp a reading hours before it reaches the
# database, so an hourly build looks back further than the last hour.
OVERLAP = timedelta(hours=6)
EVENTS_KEPT = 1000
EVENTS_KEPT_PER_KIND = 500
REBALANCES_KEPT = 200
HASH_CHUNK = 500

MOVER_WINDOWS = {"1h": 3600, "1d": DAY, "7d": 7 * DAY, "30d": 30 * DAY}

Points = list[list[Any]]  # [[timestamp, value, ...], ...], oldest first


# ---------------------------------------------------------------- hashes


async def _read_hash(redis_client: Any, key: str) -> dict[str, Any]:
    raw = await redis_client.hgetall(key)
    return {k.decode(): store.unpack(v) for k, v in raw.items()}


async def _write_hash(
    redis_client: Any, key: str, values: Mapping[str, Any], *, replace: bool
) -> None:
    """Write packed fields. ``replace`` swaps the whole hash in one step."""
    target = f"{key}:next" if replace else key
    if replace:
        await redis_client.delete(target)
    items = [(k, store.pack(v)) for k, v in values.items()]
    for i in range(0, len(items), HASH_CHUNK):
        await redis_client.hset(target, mapping=dict(items[i : i + HASH_CHUNK]))
    if replace:
        await (redis_client.rename(target, key) if items else redis_client.delete(key))


# ---------------------------------------------------------------- series


_SCORE_ARRAYS = ", ".join(
    f"array_agg({c}::float8 ORDER BY computed_at) AS {c}" for c in store.SCORE_COLUMNS
)


async def _scores_since(session: AsyncSession, since: datetime) -> dict[str, Points]:
    """Score points after ``since``, with the last one before it: scores
    are stored only when they change, so that one still applies."""
    columns = ", ".join(store.SCORE_COLUMNS)
    rows = await session.execute(
        text(
            f"""
            SELECT agent_id::text AS id,
                   array_agg(extract(epoch FROM computed_at)::float8 ORDER BY computed_at) AS ts,
                   {_SCORE_ARRAYS}
            FROM (
                SELECT agent_id, computed_at, {columns}
                FROM scores WHERE computed_at >= :since
                UNION ALL
                SELECT p.* FROM agents a CROSS JOIN LATERAL (
                    SELECT agent_id, computed_at, {columns}
                    FROM scores WHERE agent_id = a.id AND computed_at < :since
                    ORDER BY computed_at DESC LIMIT 1
                ) p
            ) s
            GROUP BY agent_id
            """
        ),
        {"since": since},
    )
    return {r.id: _zip(r.ts, *(getattr(r, c) for c in store.SCORE_COLUMNS)) for r in rows}


def _zip(*columns: Iterable[Any]) -> Points:
    return [list(p) for p in zip(*columns, strict=True)]


async def _signals_since(session: AsyncSession, since: datetime) -> dict[str, dict[str, Points]]:
    rows = await session.execute(
        text(
            """
            SELECT s.agent_id::text AS id, src.name::text AS source,
                   array_agg(extract(epoch FROM s.captured_at)::float8 ORDER BY s.captured_at) AS ts,
                   array_agg(s.value::float8 ORDER BY s.captured_at) AS vs
            FROM unnest(enum_range(NULL::signal_source)) AS src(name)
            JOIN signals s ON s.source = src.name AND s.captured_at >= :since
            GROUP BY s.agent_id, src.name
            """
        ),
        {"since": since},
    )
    out: dict[str, dict[str, Points]] = {}
    for r in rows:
        out.setdefault(r.id, {})[r.source] = _zip(r.ts, r.vs)
    return out


async def _daily_scores(session: AsyncSession, before: datetime) -> dict[str, Points]:
    columns = ", ".join(store.SCORE_COLUMNS)
    rows = await session.execute(
        text(
            f"""
            SELECT agent_id::text AS id,
                   array_agg(extract(epoch FROM computed_at)::float8 ORDER BY computed_at) AS ts,
                   {_SCORE_ARRAYS}
            FROM (
                SELECT DISTINCT ON (agent_id, date_trunc('day', computed_at))
                       agent_id, computed_at, {columns}
                FROM scores WHERE computed_at < :before
                ORDER BY agent_id, date_trunc('day', computed_at), computed_at DESC
            ) d
            GROUP BY agent_id
            """
        ),
        {"before": before},
    )
    return {r.id: _zip(r.ts, *(getattr(r, c) for c in store.SCORE_COLUMNS)) for r in rows}


async def _daily_signals(session: AsyncSession, before: datetime) -> dict[str, dict[str, Points]]:
    rows = await session.execute(
        text(
            """
            SELECT agent_id::text AS id, source::text AS source,
                   array_agg(extract(epoch FROM captured_at)::float8 ORDER BY captured_at) AS ts,
                   array_agg(value::float8 ORDER BY captured_at) AS vs
            FROM (
                SELECT DISTINCT ON (agent_id, source, date_trunc('day', captured_at))
                       agent_id, source, captured_at, value
                FROM signals WHERE captured_at < :before
                ORDER BY agent_id, source, date_trunc('day', captured_at), captured_at DESC
            ) d
            GROUP BY agent_id, source
            """
        ),
        {"before": before},
    )
    out: dict[str, dict[str, Points]] = {}
    for r in rows:
        out.setdefault(r.id, {})[r.source] = _zip(r.ts, r.vs)
    return out


def merge_points(old: Points, new: Points, keep_from: float) -> Points:
    """Join two runs of points, newest version of each timestamp winning,
    and drop those before ``keep_from``."""
    by_ts = {p[0]: p for p in old}
    by_ts.update({p[0]: p for p in new})
    return [by_ts[t] for t in sorted(by_ts) if t >= keep_from]


def with_carry(points: Points, keep_from: float) -> Points:
    """Points from ``keep_from`` plus the last one before it."""
    first = bisect_right(points, keep_from, key=lambda p: p[0])
    return points[max(0, first - 1) :]


async def _update_series(
    session: AsyncSession, redis_client: Any, now: datetime, last_built: datetime | None
) -> dict[str, Points]:
    """Bring the per-agent series up to date. Returns recent scores."""
    horizon = now - timedelta(days=store.RECENT_DAYS)
    start = horizon.timestamp()
    if last_built is None:
        scores = await _scores_since(session, horizon)
        await _write_hash(redis_client, store.RECENT_SCORES, scores, replace=True)
        signals = await _signals_since(session, horizon)
        await _write_hash(redis_client, store.RECENT_SIGNALS, signals, replace=True)
        daily = await _daily_scores(session, horizon)
        await _write_hash(redis_client, store.DAILY_SCORES, daily, replace=True)
        daily_signals = await _daily_signals(session, horizon)
        await _write_hash(redis_client, store.DAILY_SIGNALS, daily_signals, replace=True)
        return scores

    since = last_built - OVERLAP
    scores = await _read_hash(redis_client, store.RECENT_SCORES)
    changed: dict[str, Any] = {}
    for aid, points in (await _scores_since(session, since)).items():
        old = scores.get(aid, [])
        merged = with_carry(merge_points(old, points, float("-inf")), start)
        if merged != old:
            changed[aid] = scores[aid] = merged
    await _write_hash(redis_client, store.RECENT_SCORES, changed, replace=False)

    fresh = await _signals_since(session, since)
    ids = list(fresh)
    for i in range(0, len(ids), HASH_CHUNK):
        chunk = ids[i : i + HASH_CHUNK]
        stored = await redis_client.hmget(store.RECENT_SIGNALS, chunk)
        updated: dict[str, Any] = {}
        for aid, raw in zip(chunk, stored, strict=True):
            series = store.unpack(raw) or {}
            for source, points in fresh[aid].items():
                series[source] = merge_points(series.get(source, []), points, start)
            updated[aid] = series
        await _write_hash(redis_client, store.RECENT_SIGNALS, updated, replace=False)
    return scores


# ---------------------------------------------------------------- derived


def score_at(points: Points, ts: float) -> float | None:
    """The headline score in force at ``ts``."""
    i = bisect_right(points, ts, key=lambda p: p[0])
    return None if i == 0 else points[i - 1][1]


def mover_base(points: Points, ts: float) -> float | None:
    """Score at the start of a window, or the first one inside it when
    the agent has no earlier history."""
    at = score_at(points, ts)
    return at if at is not None or not points else points[0][1]


def rank(agents: list[dict[str, Any]], key: str) -> dict[str, int]:
    """1-based rank within entity_kind by ``key``, unscored last."""
    ordered = sorted(
        agents, key=lambda a: (a[key] is None, -(a[key] or 0.0), a["row"].slug)
    )
    seen: dict[str, int] = {}
    out = {}
    for a in ordered:
        kind = a["row"].entity_kind
        seen[kind] = seen.get(kind, 0) + 1
        out[a["id"]] = seen[kind]
    return out


def marks(window: str, now: float, first: float) -> list[float]:
    """The moments a sector chart samples: hourly to 7d, daily beyond."""
    if window in ("1d", "7d"):
        n, step = (24 if window == "1d" else 168), 3600
    else:
        span = {"30d": 30, "90d": 90}.get(window) or max(1, int((now - first) // DAY))
        n, step = span, DAY
    return [now - i * step for i in range(n, -1, -1)]


def sector_histories(
    members: Mapping[tuple[str, str], list[str]],
    recent: Mapping[str, Points],
    daily: Mapping[str, Points],
    now: float,
) -> dict[str, list[list[Any]]]:
    """Average score of each sector over time, per chart window.

    Every member counts at every moment with the score it had then.
    Averaging only the rows stored in a bucket, as the SQL version does,
    leaves out members whose score hadn't changed.
    """
    ids = sorted({aid for group in members.values() for aid in group})
    if not ids:
        return {}
    column = {aid: i for i, aid in enumerate(ids)}
    # ``recent`` opens with the point in force at its start, so from
    # there on it is complete; ``daily`` covers what came before.
    series = {}
    for aid in ids:
        r = recent.get(aid, [])
        d = [p for p in daily.get(aid, []) if not r or p[0] < r[0][0]]
        series[aid] = [(p[0], p[1]) for p in (*d, *r)]
    first = min((s[0][0] for s in series.values() if s), default=now)
    out: dict[str, list[list[Any]]] = {}
    for window in ("1d", "7d", "30d", "90d", "all"):
        at = marks(window, now, first)
        grid = np.full((len(at), len(ids)), np.nan)
        for aid, points in series.items():
            if not points:
                continue
            where = np.searchsorted([p[0] for p in points], at, side="right") - 1
            values = np.array([p[1] for p in points], dtype=float)
            grid[:, column[aid]] = np.where(where >= 0, values[np.maximum(where, 0)], np.nan)
        for (kind, value), group in members.items():
            part = grid[:, [column[a] for a in group]]
            counts = np.sum(~np.isnan(part), axis=1)
            totals = np.nansum(part, axis=1)
            out[f"{kind}|{value}|{window}"] = [
                [t, round(float(total / n), 3), int(n)]
                for t, total, n in zip(at, totals, counts, strict=True)
                if n
            ]
    return out


# ---------------------------------------------------------------- core


_AGENTS_SQL = f"""
    SELECT {queries.AGENT_COLS}, a.hf_org, a.hf_model_ids, a.package_names,
           a.arxiv_ids, a.eligibility_status, a.eligibility_score,
           a.eligibility_reasons, a.manipulation_flags,
           cs.agent_score, cs.adoption, cs.quality, cs.momentum, cs.community,
           cs.efficiency, cs.manipulation_resistance, cs.computed_at,
           dc.raw_payload,
           at30.agent_score AS score_at_30d
    FROM agents a
    LEFT JOIN LATERAL (
        SELECT * FROM scores s WHERE s.agent_id = a.id
        ORDER BY s.computed_at DESC LIMIT 1
    ) cs ON true
    LEFT JOIN LATERAL (
        SELECT s.agent_score FROM scores s
        WHERE s.agent_id = a.id
          AND s.computed_at >= a.discovered_at + interval '30 days'
        ORDER BY s.computed_at ASC LIMIT 1
    ) at30 ON true
    -- Only models have facts to show; other payloads can be large.
    LEFT JOIN LATERAL (
        SELECT c.raw_payload FROM discovery_candidates c
        WHERE c.promoted_to_agent_id = a.id AND a.entity_kind = 'foundation_model'
        ORDER BY c.found_at DESC LIMIT 1
    ) dc ON true
"""

_DETAIL = (
    "hf_org", "hf_model_ids", "package_names", "arxiv_ids", "eligibility_status",
    "eligibility_reasons", "manipulation_flags",
)


async def _agents(
    session: AsyncSession, scores: Mapping[str, Points], now: datetime
) -> list[dict[str, Any]]:
    ts = now.timestamp()
    tags: dict[str, list[dict[str, str]]] = {}
    for r in await session.execute(
        text(
            """
            SELECT at.agent_id::text AS id, t.kind::text AS kind, t.value, t.display_name
            FROM agent_tags at JOIN tags t ON t.id = at.tag_id
            ORDER BY t.kind, t.value
            """
        )
    ):
        tags.setdefault(r.id, []).append(
            {"kind": r.kind, "value": r.value, "display_name": r.display_name}
        )

    found: list[dict[str, Any]] = []
    for row in await session.execute(text(_AGENTS_SQL)):
        aid = str(row.id)
        found.append(
            {
                "id": aid,
                "row": row,
                "now": float(row.agent_score) if row.agent_score is not None else None,
                "day_ago": score_at(scores.get(aid, []), ts - DAY),
            }
        )
    admitted = [a for a in found if a["row"].eligibility_status == "admitted"]
    rank_now, rank_then = rank(admitted, "now"), rank(admitted, "day_ago")
    openrouter = await _openrouter_ranks(session)

    out = []
    for a in found:
        row, aid = a["row"], a["id"]
        own_tags = tags.get(aid, [])
        summary = queries.agent_summary(
            SimpleNamespace(
                **row._mapping,
                score_24h_ago=a["day_ago"],
                rank_now=rank_now.get(aid),
                rank_24h_ago=rank_then.get(aid) if a["day_ago"] is not None else None,
                tag_pairs=[f"{t['kind']}:{t['value']}" for t in own_tags],
            )
        )
        points = scores.get(aid, [])
        out.append(
            {
                "summary": summary,
                "detail": {
                    **{k: getattr(row, k) for k in _DETAIL},
                    "eligibility_score": (
                        float(row.eligibility_score)
                        if row.eligibility_score is not None
                        else None
                    ),
                },
                "tags": own_tags,
                "base": {w: mover_base(points, ts - s) for w, s in MOVER_WINDOWS.items()},
                "past": {w: score_at(points, ts - s) for w, s in MOVER_WINDOWS.items()},
                "retention": queries.retention_badge(
                    row.discovered_at, a["now"], row.score_at_30d, now
                ),
                "openrouter_rank": (
                    openrouter.get(aid) if row.entity_kind == "foundation_model" else None
                ),
            }
        )
    return out


async def _openrouter_ranks(session: AsyncSession) -> dict[str, dict[str, Any]]:
    rows = await queries.openrouter_volumes(session)
    if len(rows) < 2:
        return {}
    return {
        str(aid): {"rank": i, "total": len(rows), "tokens_30d": value}
        for i, (aid, value) in enumerate(rows, start=1)
    }


async def _indexes(session: AsyncSession, now: datetime) -> list[dict[str, Any]]:
    history: dict[str, Points] = {}
    # All of the last month, then one a day.
    for r in await session.execute(
        text(
            """
            SELECT index_id::text AS id, extract(epoch FROM captured_at)::float8 AS ts,
                   composite_value::float8 AS v
            FROM (
                SELECT index_id, captured_at, composite_value FROM index_snapshots
                WHERE captured_at >= :horizon
                UNION ALL
                SELECT * FROM (
                    SELECT DISTINCT ON (index_id, date_trunc('day', captured_at))
                           index_id, captured_at, composite_value
                    FROM index_snapshots WHERE captured_at < :horizon
                    ORDER BY index_id, date_trunc('day', captured_at), captured_at DESC
                ) d
            ) s ORDER BY captured_at
            """
        ),
        {"horizon": now - timedelta(days=store.RECENT_DAYS)},
    ):
        history.setdefault(r.id, []).append([r.ts, r.v])
    members: dict[str, list[dict[str, Any]]] = {}
    for r in await session.execute(
        text(
            """
            SELECT index_id::text AS id, agent_id::text AS agent_id,
                   weight::float8 AS weight, added_at
            FROM index_members WHERE removed_at IS NULL
            """
        )
    ):
        members.setdefault(r.id, []).append(
            {"agent_id": r.agent_id, "weight": r.weight, "added_at": r.added_at}
        )
    out = []
    for r in await session.execute(
        text("SELECT id, slug, name, methodology_md, rebalance_frequency FROM indexes")
    ):
        iid = str(r.id)
        rebalances = await queries.index_rebalances(session, slug=r.slug, limit=REBALANCES_KEPT)
        points = history.get(iid, [])
        out.append(
            {
                **dict(r._mapping),
                "composite_value": points[-1][1] if points else None,
                "last_rebalance_at": rebalances[0]["run_at"] if rebalances else None,
                "members": members.get(iid, []),
                "history": points,
                "rebalances": rebalances,
            }
        )
    return out


async def _events(session: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    """Newest events overall (under "") and per kind."""
    recent, _ = await queries.list_events(session, kind=None, limit=EVENTS_KEPT, offset=0)
    out = {"": recent}
    kinds = (
        await session.execute(text("SELECT unnest(enum_range(NULL::event_kind))::text"))
    ).scalars()
    for kind in list(kinds):
        rows, _ = await queries.list_events(
            session, kind=kind, limit=EVENTS_KEPT_PER_KIND, offset=0
        )
        out[kind] = rows
    return out


def _sector_tables(
    agents: list[dict[str, Any]], names: Mapping[tuple[str, str], str]
) -> tuple[dict[str, list[dict[str, Any]]], dict[tuple[str, str], list[str]]]:
    members: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for a in agents:
        if a["detail"]["eligibility_status"] != "admitted":
            continue
        for t in a["tags"]:
            if t["kind"] in queries.SECTOR_KINDS:
                members.setdefault((t["kind"], t["value"]), []).append(a)

    def mean(values: list[float | None]) -> float | None:
        known = [v for v in values if v is not None]
        return sum(known) / len(known) if known else None

    tables: dict[str, list[dict[str, Any]]] = {}
    for kind in ("capability", "deployment", "maturity"):
        for window in ("1d", "7d", "30d"):
            rows: list[dict[str, Any]] = []
            for (k, value), group in members.items():
                if k != kind:
                    continue
                now = mean([a["summary"]["score"]["agent_score"] for a in group])
                then = mean([a["past"][window] for a in group])
                delta = now - then if now is not None and then is not None else None
                rows.append(
                    {
                        "value": value,
                        "display_name": names[(k, value)],
                        "members": len(group),
                        "avg_now": now,
                        "avg_then": then,
                        "delta": delta,
                        "verdict": queries.sector_verdict(delta),
                    }
                )
            rows.sort(key=lambda r: (r["avg_now"] is None, -(r["avg_now"] or 0.0), r["value"]))
            tables[f"{kind}|{window}"] = rows
    return tables, {k: [str(a["summary"]["id"]) for a in g] for k, g in members.items()}


async def _update_embeddings(session: AsyncSession, redis_client: Any, *, full: bool) -> int:
    """Refresh the similarity vectors, reading only new agents' unless full."""
    wanted = [
        str(r.id)
        for r in await session.execute(
            text(
                "SELECT id FROM agents WHERE embedding IS NOT NULL "
                "AND eligibility_status = 'admitted' ORDER BY id"
            )
        )
    ]
    held: dict[str, Any] = {}
    if not full:
        existing = unpack_embeddings(await redis_client.get(store.EMBEDDINGS))
        if existing is not None:
            held = dict(zip(existing[0], existing[1], strict=True))
    missing = [aid for aid in wanted if aid not in held]
    if not missing and len(held) == len(wanted):
        return len(wanted)
    for i in range(0, len(missing), HASH_CHUNK):
        for r in await session.execute(
            text(
                "SELECT id::text AS id, embedding::text AS e FROM agents "
                "WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": [uuid.UUID(m) for m in missing[i : i + HASH_CHUNK]]},
        ):
            vector = np.array(r.e[1:-1].split(","), dtype=np.float32)
            norm = float(np.linalg.norm(vector))
            held[r.id] = vector / norm if norm else vector
    ids = [aid for aid in wanted if aid in held]
    matrix = np.array([held[aid] for aid in ids], dtype=np.float32)
    await redis_client.set(
        store.EMBEDDINGS,
        len(ids).to_bytes(4, "big") + "".join(ids).encode() + matrix.tobytes(),
    )
    return len(ids)


async def _write_realtime(redis_client: Any, core: dict[str, Any]) -> None:
    """The first frame each live connection gets (see apps/realtime)."""
    by_id = {str(a["summary"]["id"]): a["summary"] for a in core["agents"]}
    envelope = (*store.SCORE_COLUMNS[:5], "manipulation_resistance", "computed_at")
    agents = {
        s["slug"]: store.to_json(
            {
                "agent": {
                    k: s[k] for k in ("id", "slug", "name", "description", "discovered_at")
                },
                "score": {k: s["score"][k] for k in envelope},
            }
        )
        for s in by_id.values()
    }
    indexes = {}
    for i in core["indexes"]:
        members: list[dict[str, Any]] = [
            {
                "slug": by_id[m["agent_id"]]["slug"],
                "name": by_id[m["agent_id"]]["name"],
                "weight": m["weight"],
                "agent_score": by_id[m["agent_id"]]["score"]["agent_score"],
            }
            for m in i["members"]
            if m["agent_id"] in by_id
        ]
        members.sort(key=lambda m: (m["agent_score"] is None, -(m["agent_score"] or 0.0)))
        keys = (
            "id", "slug", "name", "methodology_md", "rebalance_frequency",
            "composite_value", "last_rebalance_at",
        )
        indexes[i["slug"]] = store.to_json(
            {
                "index": {**{k: i[k] for k in keys}, "members_count": len(i["members"])},
                "members": members,
            }
        )
    pipe = redis_client.pipeline(transaction=True)
    pipe.set(store.RT_EVENTS, store.to_json(core["events"][""][:50]))
    for key, values in ((store.RT_AGENTS, agents), (store.RT_INDEXES, indexes)):
        pipe.delete(key)
        if values:
            pipe.hset(key, mapping=values)
    await pipe.execute()


async def build(session: AsyncSession, redis_client: Any, *, full: bool = False) -> dict[str, Any]:
    """Build and publish. ``redis_client`` must return bytes."""
    t0 = time.monotonic()
    now = datetime.now(UTC)
    state = store.unpack(await redis_client.get(store.STATE))
    if not state or not await redis_client.exists(store.RECENT_SCORES):
        full = True
    last_built = None if full else datetime.fromisoformat(state["built_at"])

    scores = await _update_series(session, redis_client, now, last_built)
    agents = await _agents(session, scores, now)
    tags = await queries.list_tags(session)
    names = {(t["kind"], t["value"]): t["display_name"] for t in tags}
    sectors, members = _sector_tables(agents, names)

    benchmarks: dict[str, list[dict[str, Any]]] = {}
    for row in await queries.all_benchmarks(session):
        benchmarks.setdefault(str(row.pop("agent_id")), []).append(row)
    await _write_hash(redis_client, store.BENCHMARKS, benchmarks, replace=True)
    embeddings = await _update_embeddings(session, redis_client, full=full)

    version = uuid.uuid4().hex[:12]
    core = {
        "version": version,
        "built_at": now.isoformat(),
        "agents": agents,
        "tags": tags,
        "facets": await queries.facet_counts(session),
        "indexes": await _indexes(session, now),
        "events": await _events(session),
        "sectors": sectors,
        "sector_history": sector_histories(
            members, scores, await _read_hash(redis_client, store.DAILY_SCORES), now.timestamp()
        ),
        "admin": await queries.admin_status(session),
    }
    packed = store.pack(core)
    await _write_realtime(redis_client, core)
    # Last, and together: readers see either the old build or the new.
    pipe = redis_client.pipeline(transaction=True)
    pipe.set(store.CORE, packed)
    pipe.set(store.VERSION, version)
    pipe.set(store.STATE, store.pack({"built_at": now.isoformat()}))
    await pipe.execute()
    result = {
        "version": version,
        "full": full,
        "agents": len(agents),
        "embeddings": embeddings,
        "core_mb": round(len(packed) / 1e6, 2),
        "seconds": round(time.monotonic() - t0, 1),
    }
    log.info("snapshot built: %s", result)
    return result
