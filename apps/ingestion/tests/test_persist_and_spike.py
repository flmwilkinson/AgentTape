"""Collect -> queue -> store, against a real Redis and Postgres.

The promise under test: a changed reading is announced at once, stored
once, and never lost, whatever happens to the database in between.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
import pytest_asyncio
from ingestion import queue
from ingestion.config import Settings
from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_reset_data")]

STARS = SignalSource.GITHUB_STARS
NOW = datetime.now(UTC)


class _CannedIngestor(Ingestor):
    name: ClassVar[str] = "_canned"
    source: ClassVar[SignalSource] = STARS
    tier: ClassVar[str] = "fast"
    readings: ClassVar[list[SignalReading]] = []

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        return self.readings


async def _collect(client, aid, value, *, minutes=0, source=STARS) -> dict[str, int]:
    ing = _CannedIngestor(Settings())
    ing.readings = [SignalReading(aid, source, value, NOW + timedelta(minutes=minutes))]  # type: ignore[misc]
    try:
        return await ing.collect([_row(aid)], client)
    finally:
        await ing.aclose()


def _row(aid: uuid.UUID) -> AgentRow:
    return AgentRow(aid, "an-agent", "Agent", None, None, None, None, None, {"k": "é"}, "application")


async def _make_agent(session) -> uuid.UUID:
    aid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO agents (id, slug, name, discovered_via, eligibility_status) "
            "VALUES (:id, :slug, 'agent', 'github_search', 'admitted')"
        ),
        {"id": aid, "slug": f"a-{aid.hex[:6]}"},
    )
    await session.commit()
    return aid


async def _signals(session, aid) -> list[float]:
    rows = await session.execute(
        text("SELECT value FROM signals WHERE agent_id = :a ORDER BY captured_at"), {"a": aid}
    )
    return [float(r[0]) for r in rows]


async def _spikes(session, aid) -> list[dict]:
    rows = await session.execute(
        text("SELECT payload FROM events WHERE agent_id = :a AND kind = 'signal_spike'"),
        {"a": aid},
    )
    return [r[0] for r in rows]


@pytest_asyncio.fixture
async def seeded(real_redis):
    """Redis that already knows the past values (the normal state)."""
    await real_redis.set(queue.SEEDED, "yes")
    return real_redis


async def test_reading_waits_in_the_queue_then_is_stored_once(session, seeded):
    aid = await _make_agent(session)
    stats = await _collect(seeded, aid, 100.0)
    assert (stats["written"], stats["changed"], stats["spiked"]) == (1, 0, 0)
    assert await _signals(session, aid) == []

    assert await queue.flush(session, seeded) == {"stored": 1, "repeats": 0, "left": 0}
    assert await _signals(session, aid) == [100.0]
    await queue.flush(session, seeded)
    assert await _signals(session, aid) == [100.0]


async def test_token_counts_in_the_hundreds_of_trillions_are_stored(session, seeded):
    aid = await _make_agent(session)
    tokens = SignalSource.OPENROUTER_TOKEN_VOLUME_30D
    await _collect(seeded, aid, 302260058256643.0, source=tokens)
    await queue.flush(session, seeded)
    assert await _signals(session, aid) == [302260058256643.0]


@pytest.mark.parametrize("bad", [1e24, float("inf"), float("nan")])
async def test_a_value_too_big_to_store_does_not_block_the_queue(session, seeded, bad):
    aid = await _make_agent(session)
    await _collect(seeded, aid, bad)
    await _collect(seeded, aid, 5.0, minutes=5)
    assert await queue.flush(session, seeded) == {"stored": 1, "repeats": 0, "left": 0}
    assert await _signals(session, aid) == [5.0]


async def test_unchanged_reading_is_dropped(session, seeded):
    aid = await _make_agent(session)
    await _collect(seeded, aid, 0.1234567)  # stored at 6 decimals
    stats = await _collect(seeded, aid, 0.1234567, minutes=5)
    assert (stats["written"], stats["deduped"]) == (0, 1)


async def test_every_change_between_windows_is_kept(session, seeded):
    aid = await _make_agent(session)
    for i, v in enumerate((10.0, 11.0, 12.0)):
        await _collect(seeded, aid, v, minutes=i)
    await queue.flush(session, seeded)
    assert await _signals(session, aid) == [10.0, 11.0, 12.0]


async def test_change_is_announced_before_it_is_stored(seeded):
    aid = uuid.uuid4()
    pubsub = seeded.pubsub()
    await pubsub.subscribe("events.global", "events.agent.an-agent")
    await _collect(seeded, aid, 50.0)
    await _collect(seeded, aid, 200.0, minutes=5)
    got = []
    for _ in range(40):
        m = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.05)
        if m:
            got.append((m["channel"], json.loads(m["data"])))
    await pubsub.aclose()
    on_global = [m for c, m in got if c == "events.global"]
    assert [m.get("tick", m["kind"]) for m in on_global] == ["initial", "change", "signal_spike"]
    assert on_global[2]["multiplier"] == 4.0
    assert len([m for c, m in got if c == "events.agent.an-agent"]) == 3


async def test_spike_is_stored_as_an_event(session, seeded):
    aid = await _make_agent(session)
    await _collect(seeded, aid, 50.0)
    await _collect(seeded, aid, 200.0, minutes=5)
    await queue.flush(session, seeded)
    (spike,) = await _spikes(session, aid)
    assert (spike["prior"], spike["value"]) == (50.0, 200.0)


async def test_zero_to_one_is_not_a_spike(session, seeded):
    aid = await _make_agent(session)
    await _collect(seeded, aid, 0.0)
    assert (await _collect(seeded, aid, 1.0, minutes=5))["spiked"] == 0


async def test_failed_store_keeps_the_queue_and_retry_does_not_double(session, seeded, monkeypatch):
    """The commit fails, then the process dies after a commit but before
    clearing the queue. Neither loses nor repeats the reading."""
    aid = await _make_agent(session)
    await _collect(seeded, aid, 5.0)
    await _collect(seeded, aid, 50.0, minutes=1)

    async def broken_commit():
        raise ConnectionError("database suspended")

    with monkeypatch.context() as m:
        m.setattr(session, "commit", broken_commit)
        with pytest.raises(ConnectionError):
            await queue.flush(session, seeded)
    await session.rollback()
    assert await seeded.xlen(queue.STREAM) == 2

    class DiesBeforeDelete:
        def __getattr__(self, name):
            return getattr(seeded, name)

        async def xdel(self, *a):
            raise ConnectionError("killed")

    with pytest.raises(ConnectionError):
        await queue.flush(session, DiesBeforeDelete())
    await queue.flush(session, seeded)
    assert await _signals(session, aid) == [5.0, 50.0]
    assert len(await _spikes(session, aid)) == 1


async def test_deleted_agent_does_not_block_the_queue(session, seeded):
    aid = await _make_agent(session)
    await _collect(seeded, uuid.uuid4(), 1.0)
    await _collect(seeded, aid, 2.0)
    await queue.flush(session, seeded)
    assert await _signals(session, aid) == [2.0]
    assert await seeded.xlen(queue.STREAM) == 0


async def test_wiped_redis_does_not_restore_known_values(session, real_redis):
    """Without the memory of past values every reading looks new. The
    store step compares with the database instead."""
    same, moved = await _make_agent(session), await _make_agent(session)
    for a in (same, moved):
        await session.execute(
            text(
                "INSERT INTO signals (id, captured_at, agent_id, source, value) "
                "VALUES (gen_random_uuid(), now() - interval '1 day', :a, 'github_stars', 7)"
            ),
            {"a": a},
        )
    await session.commit()
    await _collect(real_redis, same, 7.0)
    await _collect(real_redis, moved, 8.0)
    assert (await queue.flush(session, real_redis))["repeats"] == 1
    assert await _signals(session, same) == [7.0]
    assert await _signals(session, moved) == [7.0, 8.0]


async def test_reseed_follows_database_but_keeps_queued_values(session, real_redis):
    stored, queued = await _make_agent(session), await _make_agent(session)
    await real_redis.set(queue.SEEDED, "yesterday")
    await _collect(real_redis, stored, 3.0)
    await queue.flush(session, real_redis)
    # A cleanup removes the row: the next reading must count as new.
    await session.execute(text("DELETE FROM signals WHERE agent_id = :a"), {"a": stored})
    await session.commit()
    await _collect(real_redis, queued, 4.0)
    assert await queue.reseed_if_due(session, real_redis)
    assert not await queue.reseed_if_due(session, real_redis)
    assert (await _collect(real_redis, stored, 3.0))["written"] == 1
    assert (await _collect(real_redis, queued, 4.0))["deduped"] == 1


async def test_agent_cache_round_trip(real_redis):
    assert await queue.cached_agents(real_redis) is None
    row = _row(uuid.uuid4())
    await queue.cache_agents(real_redis, [row])
    assert await queue.cached_agents(real_redis) == [row]


async def test_window_turn_stores_the_queue(session, settings_with_db, redis_url, seeded, monkeypatch):
    """The whole ingestion turn, asked for the way scoring asks."""
    from ingestion.window import handle_window
    from ingestion.window_worker import serve

    monkeypatch.setenv("REDIS_URL", redis_url)
    aid = await _make_agent(session)
    await _collect(seeded, aid, 9.0)
    worker = asyncio.create_task(serve(redis_url, "ingestion", handle_window))
    try:
        late = {"id": "late", "deadline": 0}
        await seeded.rpush("window:cmd:ingestion", json.dumps(late))
        command = {"id": "w1", "deadline": datetime.now(UTC).timestamp() + 30}
        await seeded.rpush("window:cmd:ingestion", json.dumps(command))
        ack = await seeded.blpop(["window:ack:w1:ingestion"], timeout=30)
    finally:
        worker.cancel()
    assert ack is not None
    result = json.loads(ack[1])
    assert result["ok"], result
    assert (result["stored"], result["agents"]) == (1, 1)
    assert await seeded.exists("window:worker:ingestion")
    assert not await seeded.exists("window:ack:late:ingestion")
    assert [a.id for a in await queue.cached_agents(seeded) or []] == [aid]


async def test_window_runs_the_booked_benchmark_source(
    session, settings_with_db, redis_url, seeded, monkeypatch
):
    from ingestion import window
    from ingestion.sources import benchmarks

    aid = await _make_agent(session)
    await session.execute(
        text("UPDATE agents SET name = 'Zyphrotron', slug = 'zyphrotron' WHERE id = :a"), {"a": aid}
    )
    await session.commit()

    async def page(_http, _url):
        return (
            "<table><tr><th>Model</th><th>Score</th></tr>"
            "<tr><td>Zyphrotron</td><td>61.5</td></tr></table>"
        )

    monkeypatch.setattr(benchmarks, "_fetch_html", page)
    monkeypatch.setenv("REDIS_URL", redis_url)
    await seeded.sadd(window.DIRECT, "benchmarks")

    result = await window.handle_window({})

    assert "error" not in result["direct"]["benchmarks"]
    assert result["left"] == 0
    assert len(await _signals(session, aid)) == 1
    stored = await session.scalar(
        text("SELECT count(*) FROM benchmark_results WHERE agent_id = :a AND score = 61.5"),
        {"a": aid},
    )
    assert stored == len(benchmarks.SITES)
    assert await seeded.scard(window.DIRECT) == 0


def test_worker_copies_are_identical():
    from pathlib import Path

    apps = Path(__file__).resolve().parents[2]
    copies = [
        apps / "ingestion/src/ingestion/window_worker.py",
        apps / "discovery/src/discovery/window_worker.py",
        apps / "api/src/agenttape_api/window_worker.py",
    ]
    assert len({c.read_bytes() for c in copies}) == 1
