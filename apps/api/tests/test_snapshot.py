"""The read data must say the same as the database it was built from.

Every endpoint is asked twice, once through live SQL and once through a
built snapshot, over a data set with the awkward cases in it: unrated
agents, agents younger than the window, long gaps between scores,
rejected agents, readings older than a month.
"""
from __future__ import annotations

import json
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from agenttape_api.main import CACHE_CONTROL, app
from agenttape_api.snapshot import model, store
from agenttape_api.snapshot.build import (
    build,
    marks,
    merge_points,
    mover_base,
    score_at,
    sector_histories,
    with_carry,
)
from sqlalchemy import text

pytestmark = pytest.mark.asyncio

CAPS = ("browser", "coding", "research")


async def _exec(session, sql: str, **params: Any) -> None:
    await session.execute(text(sql), params)


async def _score(session, aid, value: float, *, days: float) -> None:
    await _exec(
        session,
        "INSERT INTO scores (id, agent_id, computed_at, agent_score, adoption, quality, "
        "momentum, community, efficiency, manipulation_resistance) VALUES "
        "(gen_random_uuid(), :a, :t, :v, :v, NULL, :v, :v, NULL, 1.0)",
        a=aid, v=value, t=datetime.now(UTC) - timedelta(days=days),
    )


async def _signal(session, aid, source: str, value: float, *, days: float) -> None:
    await _exec(
        session,
        "INSERT INTO signals (id, captured_at, agent_id, source, value) VALUES "
        "(gen_random_uuid(), :t, :a, CAST(:s AS signal_source), :v)",
        a=aid, s=source, v=value, t=datetime.now(UTC) - timedelta(days=days),
    )


async def _seed(session) -> dict[str, uuid.UUID]:
    rng = random.Random(7)
    ids: dict[str, uuid.UUID] = {}
    tags = {}
    for value in CAPS:
        tags[value] = uuid.uuid4()
        await _exec(
            session,
            "INSERT INTO tags (id, kind, value, display_name) VALUES (:i, 'capability', :v, :d)",
            i=tags[value], v=value, d=value.title(),
        )
    for n in range(12):
        slug = f"agent-{n:02d}"
        aid = ids[slug] = uuid.uuid4()
        vector = None if n == 11 else str([rng.uniform(-1, 1) for _ in range(1536)])
        await _exec(
            session,
            "INSERT INTO agents (id, slug, name, description, github_repo, discovered_via, "
            "discovered_at, eligibility_status, eligibility_score, entity_kind, embedding) VALUES "
            "(:i, :s, :n, :d, :r, 'github_search', :at, :st, 0.7, :k, CAST(:e AS vector))",
            i=aid, s=slug, n=f"Tool {n}", r=f"acme/{slug}",
            d="Drives a browser" if n % 3 == 0 else None,
            at=datetime.now(UTC) - timedelta(days=100 - n),
            st="rejected" if n == 10 else "admitted",
            k="foundation_model" if n in (4, 5, 6) else "application",
            e=vector,
        )
        # One tag each: SQL's sector average counts an agent once per tag.
        await _exec(
            session, "INSERT INTO agent_tags (agent_id, tag_id) VALUES (:a, :t)",
            a=aid, t=tags[CAPS[n % 3]],
        )
    for n, slug in enumerate(ids):
        if n == 9:
            continue  # never scored
        # 7 has nothing older than 12 hours; the others go back months.
        history = (0.5, 0.2) if n == 7 else (80, 45, 33, 9, 3, 1.5, 0.3, 0.01)
        for days in history:
            await _score(session, ids[slug], round(rng.uniform(20, 90), 2), days=days)
        for days in (60, 40, 20, 5, 0.2):
            await _signal(session, ids[slug], "github_stars", rng.randint(1, 9999), days=days)
        await _signal(session, ids[slug], "hn_mentions_7d", n, days=2)
    for slug in ("agent-04", "agent-05"):
        volume = rng.randint(1, 99)
        await _signal(session, ids[slug], "openrouter_token_volume_30d", volume, days=1)
        await _exec(
            session,
            "INSERT INTO discovery_candidates (id, source, source_id, raw_payload, "
            "promoted_to_agent_id) VALUES (gen_random_uuid(), 'huggingface', :s, "
            "CAST(:p AS jsonb), :a)",
            s=slug, a=ids[slug], p=json.dumps({"openrouter_id": f"x/{slug}", "secret": 1}),
        )
    bench = uuid.uuid4()
    await _exec(session, "INSERT INTO benchmarks (id, name, max_score) VALUES (:i, 'b1', 100)", i=bench)
    for days, score in ((3, 40), (1, 55)):
        await _exec(
            session,
            "INSERT INTO benchmark_results (agent_id, benchmark_id, captured_at, score) "
            "VALUES (:a, :b, :t, :s)",
            a=ids["agent-04"], b=bench, s=score, t=datetime.now(UTC) - timedelta(days=days),
        )
    for slug, size in (("tape-100", 5), ("empty-index", 0)):
        iid = uuid.uuid4()
        await _exec(
            session,
            "INSERT INTO indexes (id, slug, name, methodology_md, rebalance_frequency, "
            "eligibility_rules) VALUES (:i, :s, :s, 'How', 'weekly', '{}')",
            i=iid, s=slug,
        )
        for aid in list(ids.values())[:size]:
            await _exec(
                session,
                "INSERT INTO index_members (index_id, agent_id, added_at, weight) "
                "VALUES (:i, :a, now(), 0.2)",
                i=iid, a=aid,
            )
        if size:
            for days in (20, 10, 1):
                await _exec(
                    session,
                    "INSERT INTO index_snapshots (id, index_id, captured_at, composite_value, "
                    "constituents) VALUES (gen_random_uuid(), :i, :t, :v, '{}')",
                    i=iid, v=50 + days, t=datetime.now(UTC) - timedelta(days=days),
                )
            await _exec(
                session,
                "INSERT INTO rebalances (id, index_id, run_at, additions, narrative_md) VALUES "
                "(gen_random_uuid(), :i, now(), CAST('[{\"agent_id\": \"x\"}]' AS jsonb), 'Text')",
                i=iid,
            )
    for n in range(8):
        await _exec(
            session,
            "INSERT INTO events (id, kind, agent_id, payload, created_at) VALUES "
            "(gen_random_uuid(), CAST(:k AS event_kind), :a, CAST(:p AS jsonb), :t)",
            k="signal_spike" if n % 2 else "score_changed", a=ids["agent-00"],
            p=json.dumps({"n": n}), t=datetime.now(UTC) - timedelta(minutes=n),
        )
    await session.commit()
    return ids


@pytest_asyncio.fixture
async def raw_redis(redis_url):
    import redis.asyncio as redis_async

    client = redis_async.from_url(redis_url)
    await client.flushdb()
    model.set_reader(None)
    try:
        yield client
    finally:
        model.set_reader(None)
        await client.aclose()


@pytest_asyncio.fixture
async def client(settings_with_db):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _serve_snapshot(session, raw_redis, *, full=False) -> dict[str, Any]:
    result = await build(session, raw_redis, full=full)
    assert await model.refresh_once(raw_redis)
    return result


SAME = [
    "/agents?limit=50",
    "/agents?sort=name&limit=4&offset=3",
    "/agents?sort=discovered&limit=5",
    "/agents?q=BROWSER",
    "/agents?tag_kind=capability&tag_value=coding",
    "/agents?entity_kind=foundation_model",
    *(f"/agents/agent-{n:02d}" for n in range(12)),
    "/agents/nope",
    "/agents/agent-00/signals?window=7d",
    "/agents/agent-00/signals?window=30d",
    "/agents/agent-00/signals?window=30d&sources=github_stars",
    "/agents/agent-00/signals?window=all",
    "/agents/agent-00/signals.csv?window=90d",
    "/agents/agent-00/score-history?window=1d",
    "/agents/agent-00/score-history?window=30d",
    "/agents/agent-00/score-history?window=all",
    "/agents/agent-00/score-history?window=all&limit=2",
    "/agents/agent-04/benchmarks",
    "/agents/agent-00/benchmarks",
    "/agents/agent-00/breakdown",
    "/agents/agent-02/similar?limit=4",
    "/agents/agent-11/similar",
    "/indexes",
    "/indexes/histories?window=30d",
    "/indexes/tape-100",
    "/indexes/empty-index",
    "/indexes/nope",
    "/indexes/tape-100/history?window=30d&limit=2",
    "/indexes/tape-100/rebalances",
    "/movers?window=1h",
    "/movers?window=1d",
    "/movers?window=7d&capability=coding",
    "/movers?window=30d&limit=3",
    "/movers?window=30d&direction=up",
    "/movers?window=30d&direction=down&limit=3",
    "/movers?window=30d&entity_kind=foundation_model",
    "/search?q=tool",
    "/search?q=agent-0&limit=3",
    "/search?q=browser&tag_kind=capability&tag_value=browser",
    "/search/suggest?q=cod",
    "/search/suggest?q=tool%201",
    "/tags",
    "/discovery/recent?limit=5",
    "/discovery/recent?entity_kind=foundation_model",
    "/sectors?kind=capability&window=7d",
    "/sectors?kind=capability&window=1d",
    "/sectors/top?kind=capability&top=2",
    "/sectors/top?entity_kind=application",
    "/sectors/nonsense/x/history",
    "/events?limit=3",
    "/events?kind=signal_spike&limit=2&offset=1",
]


def _close(a: Any, b: Any, path: str = "") -> None:
    """Equal, bar float noise."""
    if isinstance(a, float) or isinstance(b, float):
        assert a == pytest.approx(b, abs=1e-4), path
    elif isinstance(a, dict) and isinstance(b, dict):
        assert a.keys() == b.keys(), path
        for k in a:
            if k in ("tags", "facts") and not b[k]:
                continue  # some SQL paths never filled these in; the snapshot does
            _close(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list) and isinstance(b, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            _close(x, y, f"{path}[{i}]")
    else:
        assert a == b, path


def _comparable(r: httpx.Response) -> Any:
    if "json" not in r.headers["content-type"]:
        return r.text
    body = r.json()
    if isinstance(body, dict) and "hits" in body:
        for facets in body["facets"].values():
            facets.sort(key=lambda f: f["value"])
    return body


async def test_snapshot_answers_like_the_database(session, client, raw_redis, monkeypatch):
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    await _seed(session)
    from_db = {url: await client.get(url) for url in SAME}
    await _serve_snapshot(session, raw_redis)

    # From here on the database is unreachable.
    from agenttape_api import reader

    def no_database():
        raise AssertionError("the API used the database")

    monkeypatch.setattr(reader, "session_factory", no_database)
    for url in SAME:
        got = await client.get(url)
        assert got.status_code == from_db[url].status_code, url
        _close(_comparable(got), _comparable(from_db[url]), url)
    assert (await client.get("/ready")).json()["source"] == "snapshot"


async def test_results_say_where_they_place_and_scores_show_their_working(session, client, raw_redis):
    ids = await _seed(session)
    bench = (await session.execute(text("SELECT id FROM benchmarks"))).scalar_one()
    for slug, score in (("agent-00", 30), ("agent-01", 70)):
        await _exec(
            session,
            "INSERT INTO benchmark_results (agent_id, benchmark_id, captured_at, score) "
            "VALUES (:a, :b, now(), :s)", a=ids[slug], b=bench, s=score,
        )
    await session.commit()
    await _serve_snapshot(session, raw_redis)
    (row,) = (await client.get("/agents/agent-04/benchmarks")).json()
    assert (row["score"], row["percentile"], row["position"], row["tested"]) == (55, 50, 2, 3)

    assert (await client.get("/agents/agent-04/breakdown")).json() == {}
    metric = {"source": "hn_mentions_7d", "score": 60, "share": 1, "raw": 4}
    await raw_redis.hset(
        "score:breakdown", str(ids["agent-04"]), json.dumps({"momentum": {"metrics": [metric]}})
    )
    shown = (await client.get("/agents/agent-04/breakdown")).json()
    assert shown["momentum"]["metrics"] == [{**metric, "before": None}]
    assert (await client.get("/agents/nope/breakdown")).status_code == 404


async def test_hourly_build_matches_a_full_one(session, client, raw_redis):
    ids = await _seed(session)
    assert (await _serve_snapshot(session, raw_redis))["full"]

    await _score(session, ids["agent-00"], 99.0, days=0)
    await _signal(session, ids["agent-00"], "github_stars", 12345, days=0)
    await _signal(session, ids["agent-09"], "github_forks", 5, days=0.1)  # stamped 2.4h ago
    await session.commit()
    assert not (await _serve_snapshot(session, raw_redis))["full"]
    urls = [u for u in SAME if "similar" not in u]
    hourly = {u: _comparable(await client.get(u)) for u in urls}
    assert hourly["/agents?limit=50"]["items"][0]["slug"] == "agent-00"
    forks = (await client.get("/agents/agent-09/signals")).json()
    assert [s["source"] for s in forks] == ["github_forks", "github_stars"] or forks[0][
        "source"
    ] == "github_forks"

    await _serve_snapshot(session, raw_redis, full=True)
    for u in urls:
        _close(hourly[u], _comparable(await client.get(u)), u)


async def test_signals_hide_no_data_and_retired_metrics(session, client, raw_redis):
    ids = await _seed(session)
    for days in (60, 2):
        await _signal(session, ids["agent-09"], "stackoverflow_questions_7d", 0, days=days)
        await _signal(session, ids["agent-09"], "github_issue_close_rate_30d", 80, days=days)
    await _signal(session, ids["agent-09"], "github_issue_close_rate_30d", -1, days=1)
    await session.commit()
    for snapshot in (False, True):
        if snapshot:
            await _serve_snapshot(session, raw_redis)
        for window, points in (("30d", 1), ("all", 2)):
            series = (await client.get(f"/agents/agent-09/signals?window={window}")).json()
            shown = {s["source"]: [p["value"] for p in s["points"]] for s in series}
            assert shown.pop("github_issue_close_rate_30d") == [80] * points
            assert "stackoverflow_questions_7d" not in shown


async def test_failed_build_leaves_the_old_snapshot(session, client, raw_redis, monkeypatch):
    await _seed(session)
    first = await _serve_snapshot(session, raw_redis)
    from agenttape_api import queries

    async def broken(_session):
        raise ConnectionError("database went away")

    monkeypatch.setattr(queries, "facet_counts", broken)
    with pytest.raises(ConnectionError):
        await build(session, raw_redis)
    assert (await raw_redis.get(store.VERSION)).decode() == first["version"]
    assert not await model.refresh_once(raw_redis)
    assert (await client.get("/agents")).status_code == 200


async def test_wiped_redis_keeps_serving_lists(session, client, raw_redis):
    await _seed(session)
    await _serve_snapshot(session, raw_redis)
    await raw_redis.flushdb()
    assert not await model.refresh_once(raw_redis)
    assert (await client.get("/agents")).json()["total"] == 11
    assert (await client.get("/agents/agent-00/signals")).json() == []


async def test_empty_database_builds(session, client, raw_redis):
    await _serve_snapshot(session, raw_redis)
    assert (await client.get("/agents")).json()["total"] == 0
    assert (await client.get("/movers")).json() == []


async def test_realtime_frames_are_written(session, raw_redis):
    await _seed(session)
    await build(session, raw_redis)
    agent = json.loads(await raw_redis.hget(store.RT_AGENTS, "agent-00"))
    assert agent["score"]["agent_score"] is not None
    index = json.loads(await raw_redis.hget(store.RT_INDEXES, "tape-100"))
    assert len(index["members"]) == index["index"]["members_count"] == 5
    assert len(json.loads(await raw_redis.get(store.RT_EVENTS))) == 8


async def test_cache_headers(client, session):
    await _seed(session)
    assert (await client.get("/agents")).headers["cache-control"] == CACHE_CONTROL
    for path in ("/health", "/ready", "/agents/nope"):
        assert "cache-control" not in (await client.get(path)).headers


async def test_no_snapshot_and_no_database_is_a_503(client, monkeypatch):
    from agenttape_api import reader

    class Down:
        async def __aenter__(self):
            raise ConnectionRefusedError("suspended")

        async def __aexit__(self, *a):
            return None

    monkeypatch.setattr(reader, "session_factory", lambda: Down)
    assert (await client.get("/agents")).status_code == 503


# ---------------------------------------------------------------- pure parts


async def test_point_helpers():
    points = [[10, 1.0], [20, 2.0], [30, 3.0]]
    assert score_at(points, 9) is None
    assert score_at(points, 20) == 2.0
    assert score_at(points, 99) == 3.0
    assert mover_base(points, 5) == 1.0
    assert mover_base([], 5) is None
    assert with_carry(points, 25) == [[20, 2.0], [30, 3.0]]
    assert with_carry(points, 20) == [[20, 2.0], [30, 3.0]]
    assert merge_points(points, [[20, 9.0], [40, 4.0]], 20) == [[20, 9.0], [30, 3.0], [40, 4.0]]


async def test_thin_keeps_the_newest():
    assert model.thin(list(range(10)), 20) == list(range(10))
    assert model.thin(list(range(10)), 4) == [0, 3, 6, 9]
    assert model.thin(list(range(10)), 1) == [9]


async def test_sector_history_counts_members_whose_score_stood_still():
    now = 1_000_000.0
    recent = {"a": [[now - 9e5, 10.0]], "b": [[now - 9e5, 20.0], [now - 1800, 40.0]]}
    out = sector_histories({("capability", "x"): ["a", "b"]}, recent, {}, now)
    assert out["capability|x|1d"][0][1:] == [15.0, 2]
    assert out["capability|x|1d"][-1][1:] == [25.0, 2]
    assert len(marks("7d", now, 0)) == 169
