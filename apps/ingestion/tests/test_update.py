"""The update clock, the budget guard and the Redis buffer."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from ingestion import buffer, update
from ingestion.config import Settings
from ingestion.enums import SignalSource
from ingestion.write import SignalReading, write_readings
from sqlalchemy import text

from tests.conftest import FakePipeline  # type: ignore

NOON = datetime(2027, 1, 15, 12, 7, tzinfo=UTC)
NIGHT = datetime(2027, 1, 15, 2, 7, tzinfo=UTC)


class MemoryRedis:
    """The handful of Redis commands ingestion uses."""

    def __init__(self) -> None:
        self.data: dict = {}
        self.published: list = []

    async def get(self, k):
        return self.data.get(k)

    async def set(self, k, v):
        self.data[k] = str(v)

    async def incrbyfloat(self, k, v):
        self.data[k] = str(float(self.data.get(k, 0)) + v)

    async def hset(self, k, mapping):
        self.data.setdefault(k, {}).update(mapping)

    async def hgetall(self, k):
        return dict(self.data.get(k, {}))

    async def hdel(self, k, *fields):
        for f in fields:
            self.data.get(k, {}).pop(f, None)

    async def delete(self, k):
        self.data.pop(k, None)

    async def publish(self, channel, body):
        self.published.append((channel, body))

    def pipeline(self, transaction=True):
        return FakePipeline(self)

    async def aclose(self):
        pass


def test_quarter_hours_by_day_and_hourly_by_night():
    s = Settings()
    assert update.interval_minutes(NOON, s) == 15
    assert update.interval_minutes(NIGHT, s) == 60
    assert update.slot(NOON, 15) == NOON.replace(minute=0)
    assert update.next_update(NOON, 15) == NOON.replace(minute=15)
    assert update.next_update(NIGHT, 60) == NIGHT.replace(hour=3, minute=0)


def test_updates_slow_down_when_spending_too_fast():
    s = Settings()
    budget = update.awake_budget_seconds(s)
    # $6 at $0.106 a CU-hour and a quarter CU is 226 hours awake.
    assert budget / 3600 == pytest.approx(226.4, abs=0.1)
    halfway = budget * 0.45
    assert update.paced_minutes(NOON, halfway, s) == 15
    assert update.paced_minutes(NOON, budget * 0.7, s) == 60
    assert update.paced_minutes(NOON, budget * 1.01, s) == 180


def test_planned_schedule_fits_the_budget():
    """A month of planned updates, two minutes of work each."""
    s = Settings()
    day = datetime(2027, 1, 1, tzinfo=UTC)
    awake, now = timedelta(0), day
    while now < day + timedelta(days=31):
        awake += timedelta(minutes=2) + update.IDLE_TAIL
        now += timedelta(minutes=update.interval_minutes(now, s))
    assert awake.total_seconds() <= update.awake_budget_seconds(s) * 1.2


@pytest.mark.asyncio
async def test_awake_time_is_charged_once_per_update():
    r = MemoryRedis()
    start = NOON
    await r.set("cycle:started", start.isoformat())
    await r.set("cycle:saved", (start + timedelta(seconds=40)).isoformat())
    await update._charge_previous(r, start + timedelta(minutes=15))
    assert float(await r.get("neon:awake:2027-01")) == 340.0


@pytest.mark.asyncio
async def test_readings_survive_a_failed_write():
    r = MemoryRedis()
    aid = uuid.uuid4()
    await buffer.add_readings(r, [SignalReading(aid, SignalSource.GITHUB_STARS, 5, NOON)])
    assert [x.value for x in await buffer.take_readings(r)] == [5]
    # The write failed, and a newer reading arrived before the retry.
    later = NOON + timedelta(minutes=15)
    await buffer.add_readings(r, [SignalReading(aid, SignalSource.GITHUB_STARS, 6, later)])
    assert [(x.value, x.captured_at) for x in await buffer.take_readings(r)] == [(6, later)]
    await buffer.readings_written(r)
    assert await buffer.take_readings(r) == []


@pytest.mark.asyncio
async def test_latest_moves_every_time_and_history_hourly(session, settings_with_db):
    aid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO agents (id, slug, name, discovered_via, eligibility_status) "
            "VALUES (:id, 'a-hist', 'a', 'github_search', 'admitted')"
        ),
        {"id": aid},
    )
    start = datetime.now(UTC) - timedelta(hours=1)
    r = MemoryRedis()

    async def write(minutes: int, value: float) -> dict[str, int]:
        return await write_readings(
            session,
            r,
            [
                SignalReading(
                    aid, SignalSource.GITHUB_STARS, value, start + timedelta(minutes=minutes)
                )
            ],
            spike_multiplier=2.0,
            history_gap=timedelta(minutes=55),
        )

    async def state() -> tuple[float, list[float]]:
        latest = await session.execute(
            text("SELECT value FROM latest_signals WHERE agent_id = :id"), {"id": aid}
        )
        history = await session.execute(
            text("SELECT value FROM signals WHERE agent_id = :id ORDER BY captured_at"),
            {"id": aid},
        )
        return float(latest.scalar_one()), [float(x[0]) for x in history]

    await write(0, 100)
    assert await state() == (100, [100])
    assert (await write(15, 130))["written"] == 0
    assert await state() == (130, [100])
    # Unchanged since the last collection, but not yet in the history. A
    # doubling since the last history row counts even in two steps.
    await write(30, 210)
    stats = await write(56, 210)
    assert await state() == (210, [100, 210])
    assert (stats["written"], stats["changed"], stats["spiked"]) == (1, 0, 1)
    # An older reading never replaces a newer one.
    await write(20, 5)
    assert (await state())[0] == 210


@pytest.mark.asyncio
async def test_reading_for_a_deleted_agent_is_dropped(session, settings_with_db):
    gone = SignalReading(uuid.uuid4(), SignalSource.GITHUB_STARS, 1, datetime.now(UTC))
    stats = await write_readings(session, MemoryRedis(), [gone], spike_multiplier=2.0)
    assert stats["written"] == 0


@pytest.mark.asyncio
async def test_deleting_wrong_readings_removes_them_from_latest(session, settings_with_db):
    """What clean_listings does to a package credited to the wrong agent."""
    aid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO agents (id, slug, name, discovered_via, eligibility_status, "
            "package_names) VALUES (:id, 'juice', 'juice', 'github_search', 'admitted', "
            "'{}')"
        ),
        {"id": aid},
    )
    now = datetime.now(UTC)
    for source, value, hours in (
        (SignalSource.NPM_WEEKLY, 5_600_000, 3),
        (SignalSource.NPM_WEEKLY, 5_700_000, 1),
        (SignalSource.GITHUB_STARS, 10, 3),
        (SignalSource.GITHUB_STARS, 12, 1),
    ):
        await write_readings(
            session,
            MemoryRedis(),
            [SignalReading(aid, source, value, now - timedelta(hours=hours))],
            spike_multiplier=2.0,
        )

    async def latest() -> dict[str, float]:
        rows = await session.execute(
            text("SELECT source::text, value FROM latest_signals WHERE agent_id = :id"),
            {"id": aid},
        )
        return {r[0]: float(r[1]) for r in rows}

    await session.execute(
        text("DELETE FROM signals WHERE agent_id = :id AND source = 'npm_weekly'"), {"id": aid}
    )
    assert await latest() == {"github_stars": 12}
    # Only the newest gone: the one before it counts again.
    await session.execute(
        text("DELETE FROM signals WHERE agent_id = :id AND value = 12"), {"id": aid}
    )
    assert await latest() == {"github_stars": 10}
    await session.commit()

    # A reading that was still waiting when the package was removed.
    agents = await update.load_admitted_agents(session)
    waiting = [
        SignalReading(aid, SignalSource.NPM_WEEKLY, 5_800_000, now),
        SignalReading(aid, SignalSource.GITHUB_STARS, 13, now),
    ]
    assert update.still_theirs(waiting, agents) == waiting[1:]
