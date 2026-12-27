"""The saved copy answers exactly what the database would, without it."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from agenttape_api import saved
from agenttape_api.db.session import engine as get_engine
from agenttape_api.db.session import session_factory
from sqlalchemy import event, text

from tests.test_api_routes import client, seed  # type: ignore  # noqa: F401

PATHS = [
    "/agents?limit=50",
    "/agents?limit=1&offset=1",
    "/agents?sort=discovered&limit=50",
    "/agents?sort=name&limit=50",
    "/agents?q=ALPHA",
    "/agents?tag_kind=capability&tag_value=coding",
    "/agents?entity_kind=foundation_model",
    "/agents/alpha-agent",
    "/agents/beta-agent",
    "/agents/nope",
    "/agents/alpha-agent/signals?window=all",
    "/agents/alpha-agent/signals?window=7d&sources=github_stars",
    "/agents/alpha-agent/signals.csv?window=30d",
    "/agents/alpha-agent/score-history?window=all",
    "/agents/alpha-agent/score-history?window=7d&limit=1",
    "/agents/nope/score-history",
    "/agents/alpha-agent/benchmarks",
    "/agents/alpha-agent/similar",
    "/search?q=agent",
    "/search?q=beta&tag_kind=capability&tag_value=coding",
    "/search/suggest?q=al",
    "/search/suggest?q=cod",
    "/movers?window=1d",
    "/movers?window=7d&capability=coding",
    "/sectors?kind=capability&window=1d",
    "/sectors/history?kind=capability&value=coding&window=30d",
    "/sectors/top?kind=capability&top=2",
    "/indexes",
    "/indexes/history?window=7d",
    "/indexes/tape-100",
    "/indexes/tape-100/history?window=all",
    "/indexes/tape-100/rebalances",
    "/indexes/nope",
    "/events?limit=5",
    "/tags",
    "/discovery/recent?limit=5",
]


class MemoryStore:
    def __init__(self) -> None:
        self.data: dict = {}

    async def get(self, k):
        return self.data.get(k)

    async def set(self, k, v):
        self.data[k] = v.encode() if isinstance(v, str) else v

    async def hget(self, k, f):
        return self.data.get(k, {}).get(f)

    async def hset(self, k, mapping):
        self.data.setdefault(k, {}).update(mapping)

    async def hgetall(self, k):
        return {f.encode(): v for f, v in self.data.get(k, {}).items()}


@pytest.fixture
def serving(monkeypatch):
    """Serve from a saved copy, and stop again after the test."""
    store = MemoryStore()
    monkeypatch.setattr(saved._State, "site", None)
    monkeypatch.setattr(saved._State, "store", store)
    monkeypatch.setattr(saved._State, "wanted", set())
    monkeypatch.setattr(saved._State, "on", False)
    return store


@pytest.fixture
async def richer(session, seed):  # noqa: F811
    """Tags, index members, a day-old score and embeddings on the seed."""
    a, b, c = seed["a"], seed["b"], seed["c"]
    now = datetime.now(UTC)
    for aid, days, score in ((a, 3, 70.0), (b, 3, 65.0), (c, 0.5, 30.0)):
        await session.execute(
            text(
                """
                INSERT INTO scores (id, agent_id, computed_at, agent_score, adoption,
                                    momentum, community, manipulation_resistance)
                VALUES (gen_random_uuid(), :a, :at, :s, :s, :s, :s, 1)
                """
            ),
            {"a": aid, "at": now - timedelta(days=days), "s": score},
        )
    await session.execute(
        text(
            """
            INSERT INTO tags (id, kind, value, display_name)
            VALUES (gen_random_uuid(), 'capability', 'coding', 'Coding')
            ON CONFLICT DO NOTHING
            """
        )
    )
    for aid in (a, b):
        await session.execute(
            text(
                """
                INSERT INTO agent_tags (agent_id, tag_id)
                SELECT :a, id FROM tags WHERE value = 'coding'
                """
            ),
            {"a": aid},
        )
    for aid, first in ((a, 1.0), (b, 0.5), (c, 0.01)):
        vector = [first, 0.1] + [0.0] * 1534
        await session.execute(
            text("UPDATE agents SET embedding = CAST(:v AS vector) WHERE id = :a"),
            {"v": str(vector), "a": aid},
        )
        await session.execute(
            text(
                """
                INSERT INTO index_members (index_id, agent_id, added_at, weight)
                SELECT id, :a, now(), 0.3 FROM indexes WHERE slug = 'tape-100'
                """
            ),
            {"a": aid},
        )
    for hours in (30, 2, 1):
        await session.execute(
            text(
                """
                INSERT INTO index_snapshots (id, index_id, captured_at, composite_value,
                                             constituents)
                SELECT gen_random_uuid(), id, :at, :v, '[]' FROM indexes WHERE slug = 'tape-100'
                """
            ),
            {"at": now - timedelta(hours=hours), "v": 50 + hours},
        )
    await session.execute(
        text("INSERT INTO events (id, kind, agent_id, payload) "
             "VALUES (gen_random_uuid(), 'signal_spike', :a, '{}')"),
        {"a": a},
    )
    await session.commit()
    return seed


def _normal(value):
    """Times to milliseconds, so that '+00:00' and 'Z' are alike."""
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normal(v) for v in value]
    if isinstance(value, str) and len(value) > 18 and value[10] == "T":
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return round(at.timestamp() * 1000)
    return value


def _missing(saved_value, value, at=""):
    """Where the saved answer differs from the database's. It may say
    more: some queries leave tags and facts out."""
    if isinstance(value, dict) and isinstance(saved_value, dict):
        for k, v in value.items():
            if k == "tags" and not v:
                continue
            yield from _missing(saved_value.get(k, "missing"), v, f"{at}.{k}")
    elif isinstance(value, list) and isinstance(saved_value, list):
        if len(value) != len(saved_value):
            yield at, len(saved_value), len(value)
        for i, (x, y) in enumerate(zip(saved_value, value, strict=False)):
            yield from _missing(x, y, f"{at}[{i}]")
    elif isinstance(value, float) and isinstance(saved_value, float):
        if abs(saved_value - value) > 1e-6:
            yield at, saved_value, value
    elif saved_value != value:
        yield at, saved_value, value


async def _answer(client, path):  # noqa: F811
    r = await client.get(path)
    if "json" in r.headers["content-type"]:
        return r.status_code, _normal(r.json())
    rows = [line.split(",") for line in r.text.strip().splitlines()]
    return r.status_code, [rows[0]] + [
        [s, _normal(at), float(v)] for s, at, v in rows[1:]
    ]


@pytest.mark.asyncio
async def test_same_answers_without_the_database(client, richer, serving):  # noqa: F811
    expected = {p: await _answer(client, p) for p in PATHS}
    assert {code for code, _ in expected.values()} == {200, 404}

    await saved.refresh(serving, session_factory())
    saved._State.on = True
    asked: list[str] = []

    def count(_c, _cur, statement, *_rest) -> None:
        asked.append(statement)

    event.listen(get_engine().sync_engine, "before_cursor_execute", count)
    for path in PATHS:
        code, got = await _answer(client, path)
        assert code == expected[path][0], path
        assert list(_missing(got, expected[path][1])) == [], path
    assert (await client.get("/status")).json()["updated_at"]
    assert asked == []


@pytest.mark.asyncio
async def test_a_restart_serves_the_last_copy(client, richer, serving):  # noqa: F811
    await saved.refresh(serving, session_factory())
    before = saved._State.site
    again = saved.Site(
        saved._unpack(serving.data[saved.SITE]), await saved._read_vectors(serving)
    )
    assert again.data == before.data
    assert again.similar("alpha-agent", 5) == before.similar("alpha-agent", 5)
    assert again.at == before.at


@pytest.mark.asyncio
async def test_second_copy_reads_only_the_charts_it_must(richer, serving):
    await saved.refresh(serving, session_factory())
    first = dict(saved._State.site.data["charts_at"])
    # Opened, and last read over an hour ago: read again. Opened but
    # just read, or not opened: left alone.
    old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    first["alpha-agent"] = first["gamma-agent"] = old
    saved._State.site.data["charts_at"] = dict(first)
    saved._State.wanted.update(("alpha-agent", "beta-agent"))
    await saved.refresh(serving, session_factory())
    second = saved._State.site.data["charts_at"]
    assert {s for s in first if first[s] != second[s]} == {"alpha-agent"}


@pytest.mark.asyncio
async def test_nothing_saved_yet_says_come_back(client, seed, serving):  # noqa: F811
    saved._State.on = True
    r = await client.get("/agents")
    assert r.status_code == 503
    assert r.headers["retry-after"] == "60"
