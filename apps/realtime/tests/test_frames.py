"""First frames come from Redis, and match what SQL would have sent."""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from realtime import frames, snapshots

from tests.test_snapshots import _make_agent  # type: ignore

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_reset_data")]


@pytest_asyncio.fixture
async def rt(real_redis, monkeypatch):
    monkeypatch.setattr(frames, "_client", real_redis)
    return real_redis


async def test_falls_back_to_sql_before_the_first_build(session, settings_with_db, rt):
    await _make_agent(session, "a-1", score=50.0)
    assert (await frames.agent("a-1"))["score"]["agent_score"] == 50.0
    assert (await frames.ticker())["events"] == []
    assert len((await frames.watchlist(["a-1"]))["agents"]) == 1


async def test_serves_built_frames_without_the_database(session, settings_with_db, rt, monkeypatch):
    await _make_agent(session, "a-1", score=50.0)
    from_sql = await snapshots.agent_snapshot(session, "a-1")
    list_from_sql = await snapshots.watchlist_snapshot(session, ["a-1"])
    await rt.set(frames.EVENTS, json.dumps([{"id": "e"}]))
    await rt.hset(
        frames.AGENTS, "a-1", json.dumps({k: from_sql[k] for k in ("agent", "score")})
    )

    def no_database():
        raise AssertionError("used the database")

    monkeypatch.setattr(frames, "session_factory", no_database)
    assert await frames.agent("a-1") == from_sql
    assert await frames.watchlist(["a-1", "gone"]) == list_from_sql
    assert (await frames.ticker())["events"] == [{"id": "e"}]
    assert await frames.agent("gone") is None
    assert await frames.index("gone") is None
