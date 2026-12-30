"""The hourly window: order of work, failures, budget and due dates."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from scoring import budget, window
from scoring.config import Settings
from sqlalchemy import text

from tests.conftest import add_signal, make_agent  # type: ignore

NOW = datetime(2027, 1, 11, 12, 0, tzinfo=UTC)  # a Monday, a third into January


def _decide(awake_hours: float, *, now=NOW, last_hours_ago: float | None = 1, gb: float = 1.0):
    return budget.decide(
        now=now,
        awake_seconds=awake_hours * 3600,
        windows=1,
        storage_bytes=gb * 1e9,
        last_window_at=None if last_hours_ago is None else now.timestamp() - last_hours_ago * 3600,
        settings=Settings(neon_monthly_budget_usd=14.0, neon_compute_units=0.25),
    )


def test_budget_runs_hourly_while_on_pace():
    # 20 minutes an hour for 10.5 days = 84 h = $2.23 of ~$4.8 by now.
    status = _decide(84)
    assert status.decision == "run"
    assert status.compute_usd == pytest.approx(84 * 0.25 * 0.106, abs=1e-3)
    assert status.storage_usd == 0.35


def test_budget_slows_then_stops():
    assert _decide(250).decision == "slow"
    assert _decide(250, last_hours_ago=6.1).decision == "run"
    assert _decide(520, last_hours_ago=48).decision == "stop"


def test_budget_first_hours_of_a_month_are_not_over_pace():
    start = datetime(2027, 2, 1, 1, 0, tzinfo=UTC)
    assert _decide(0.6, now=start, last_hours_ago=None).decision == "run"


def test_whole_month_of_hourly_windows_fits_the_budget():
    """25 minutes awake every hour, all month, never slows down."""
    now = datetime(2027, 1, 1, tzinfo=UTC)
    awake = 0.0
    for _ in range(31 * 24):
        assert _decide(awake, now=now).decision == "run", (now, awake)
        awake += 25 / 60
        now += timedelta(hours=1)


def test_rebalance_due_once_per_monday_and_catches_up():
    monday_3am = datetime(2027, 1, 11, 3, tzinfo=UTC)
    assert not window.rebalance_due(monday_3am - timedelta(days=6), monday_3am - timedelta(minutes=1))
    assert window.rebalance_due(monday_3am - timedelta(days=7), monday_3am)
    assert not window.rebalance_due(monday_3am + timedelta(minutes=5), monday_3am + timedelta(hours=1))
    assert window.rebalance_due(monday_3am - timedelta(days=7), monday_3am + timedelta(days=3))
    assert window.rebalance_due(None, NOW)
    assert not window.rebalance_due(None, NOW + timedelta(days=1))


def test_retention_due_once_a_day_after_four():
    four = datetime(2027, 1, 11, 4, tzinfo=UTC)
    assert not window.retention_due(None, four - timedelta(minutes=1))
    assert window.retention_due("2027-01-10", four)
    assert not window.retention_due("2027-01-11", four + timedelta(hours=5))


async def _fake_service(client, name: str, seen: list, *, fail: bool = False) -> None:
    await client.set(f"window:worker:{name}", "1", ex=60)
    item = await client.blpop([f"window:cmd:{name}"], timeout=30)
    command = json.loads(item[1])
    seen.append((name, command))
    body = {"ok": False, "error": "boom"} if fail else {"ok": True}
    await client.rpush(f"window:ack:{command['id']}:{name}", json.dumps(body))


@pytest.mark.usefixtures("_reset_data")
async def test_window_runs_in_order_and_survives_a_failing_service(
    session, settings_with_db, real_redis
):
    aid = await make_agent(session, slug="a-1")
    await add_signal(session, aid, "github_stars", 500)
    await session.commit()

    seen: list = []
    services = [
        asyncio.create_task(_fake_service(real_redis, "discovery", seen, fail=True)),
        asyncio.create_task(_fake_service(real_redis, "snapshot", seen)),
    ]
    while await real_redis.exists("window:worker:discovery", "window:worker:snapshot") < 2:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    out = await window.run_window(real_redis, settings_with_db)
    await asyncio.gather(*services)

    # Ingestion is down, discovery failed: scoring and the snapshot ran.
    assert out["steps"]["ingestion"]["error"] == "not running"
    assert out["steps"]["discovery"]["error"] == "boom"
    assert out["steps"]["scoring"]["recomputed"] == 1
    assert [n for n, _ in seen] == ["discovery", "snapshot"]
    assert out["ok"] is False
    n = (await session.execute(text("SELECT count(*) FROM index_snapshots"))).scalar_one()
    assert n > 0

    status = await budget.read_status(real_redis, settings_with_db)
    assert status.windows == 1
    assert status.awake_hours >= 0.08  # the window plus the 5 idle minutes
    assert json.loads(await real_redis.get(window.LAST_RESULT_KEY))["id"] == out["id"]


async def test_window_with_database_down_changes_nothing(real_redis, monkeypatch):
    class Down:
        async def __aenter__(self):
            raise ConnectionRefusedError("suspended")

        async def __aexit__(self, *a):
            return None

    monkeypatch.setattr(window, "session_factory", lambda: Down)
    out = await window.run_window(real_redis, Settings(window_connect_seconds=0))
    assert out["ok"] is False and "database unavailable" in out["error"]
    assert (await budget.read_status(real_redis, Settings())).windows == 0


async def test_window_is_skipped_when_the_budget_is_spent(real_redis):
    key = budget.month_key(datetime.now(UTC))
    await real_redis.hset(key, mapping={"awake_seconds": 10_000_000, "windows": 5})
    assert (await window.run_window(real_redis, Settings()))["skipped"] == "stop"


async def test_ask_times_out(real_redis, monkeypatch):
    monkeypatch.setattr(window, "ACK_GRACE_SECONDS", 0)
    await real_redis.set("window:worker:ingestion", "1")
    out = await window.ask(real_redis, "w", "ingestion", 1)
    assert out == {"ok": False, "error": "timed out"}


async def test_ask_outlasts_the_redis_client_timeout(redis_url, real_redis):
    """redis-py gives up on a read after a few seconds by default."""
    import redis.asyncio as redis_async

    impatient = redis_async.from_url(redis_url, decode_responses=True, socket_timeout=3)
    await real_redis.set("window:worker:ingestion", "1")

    async def answer_late():
        await asyncio.sleep(5)
        await real_redis.rpush("window:ack:w:ingestion", json.dumps({"ok": True}))

    task = asyncio.create_task(answer_late())
    try:
        assert await window.ask(impatient, "w", "ingestion", 20) == {"ok": True}
    finally:
        await task
        await impatient.aclose()


async def test_restart_keeps_the_hourly_rhythm(redis_url, real_redis):
    s = Settings(redis_url=redis_url)
    assert await window.seconds_until_first_window(s) == 60
    await real_redis.set(budget.LAST_KEY, time.time() - 600)
    assert await window.seconds_until_first_window(s) == pytest.approx(3000, abs=5)
    await real_redis.set(budget.LAST_KEY, time.time() - 90_000)
    assert await window.seconds_until_first_window(s) == 60
