"""The clock: when the database is woken, and what ingestion does then.

Neon bills for the time the database is awake, and keeps it awake for
five minutes after the last query. So all database work happens in one
short burst per update, and every service takes its turn in the same
burst:

    ingestion   writes the readings collected since the last update
    scoring     recomputes every score and index          (scoring.cycle)
    discovery   admits new agents                         (discovery.cycle)
    api         saves a copy of what the site shows       (agenttape_api.saved)

Each stage records when it finished in Redis under ``cycle:<stage>`` and
the next stage starts when it sees a newer time than its own. Between
updates nothing here touches the database.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from ingestion import buffer
from ingestion.config import Settings
from ingestion.db import session_factory
from ingestion.enums import SignalSource
from ingestion.integrity import run_integrity_checks
from ingestion.sources.base import AgentRow, load_admitted_agents, open_redis
from ingestion.write import SignalReading, write_readings

log = logging.getLogger(__name__)

# Readings that belong to an agent only while it claims the package.
PACKAGE_SOURCES = {SignalSource.NPM_WEEKLY: "npm", SignalSource.PYPI_MONTHLY: "pypi"}

STAGES = ("collected", "scored", "promoted", "saved")
IDLE_TAIL = timedelta(minutes=5)  # Neon suspends this long after the last query
SECONDS_PER_MONTH = 30.4 * 24 * 3600


# ------------------------------------------------------------- schedule


def interval_minutes(now: datetime, settings: Settings) -> int:
    """Minutes between updates at this hour (UTC)."""
    day = settings.update_day_start_hour <= now.hour < settings.update_day_end_hour
    return settings.update_minutes_day if day else settings.update_minutes_night


def slot(now: datetime, minutes: int) -> datetime:
    """The scheduled time at or before ``now``: :00, :15, :30, :45 for 15."""
    since_midnight = now.hour * 60 + now.minute
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start + timedelta(minutes=since_midnight // minutes * minutes)


def next_update(now: datetime, minutes: int) -> datetime:
    return slot(now, minutes) + timedelta(minutes=minutes)


def awake_budget_seconds(settings: Settings) -> float:
    """How long the database may be awake in a month."""
    per_hour = settings.neon_usd_per_cu_hour * settings.neon_compute_units
    return settings.neon_monthly_budget_usd / per_hour * 3600


def paced_minutes(now: datetime, awake_seconds: float, settings: Settings) -> int:
    """The planned interval, stretched when the month is over its budget.

    Ahead of an even spend by more than a day's worth: at most hourly.
    Budget gone: every three hours, so the site still moves.
    """
    planned = interval_minutes(now, settings)
    budget = awake_budget_seconds(settings)
    if awake_seconds >= budget:
        return max(planned, 180)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elapsed = (now - month_start).total_seconds() / SECONDS_PER_MONTH
    allowed = budget * (elapsed + 1 / 30.4)
    return max(planned, 60) if awake_seconds > allowed else planned


# ---------------------------------------------------------------- state


def awake_key(now: datetime) -> str:
    return f"neon:awake:{now:%Y-%m}"


async def _time(redis_client: Any, key: str) -> datetime | None:
    raw = await redis_client.get(key)
    return datetime.fromisoformat(raw) if raw else None


async def _charge_previous(redis_client: Any, now: datetime) -> None:
    """Add the last update's awake time to the month's total."""
    started = await _time(redis_client, "cycle:started")
    if started is None:
        return
    ends = [await _time(redis_client, f"cycle:{s}") for s in STAGES]
    end = max((e for e in ends if e is not None and e >= started), default=started)
    awake = min(end - started + IDLE_TAIL, now - started)
    await redis_client.incrbyfloat(awake_key(started), awake.total_seconds())


# ------------------------------------------------------------------ run


async def tick(settings: Settings) -> bool:
    """Run an update if one is due. Called every few seconds; only looks
    at Redis until then."""
    redis_client = await open_redis(settings)
    try:
        now = datetime.now(UTC)
        awake = float(await redis_client.get(awake_key(now)) or 0)
        minutes = paced_minutes(now, awake, settings)
        started = await _time(redis_client, "cycle:started")
        if started is not None and started >= slot(now, minutes):
            return False
        await _charge_previous(redis_client, now)
        await redis_client.set("cycle:started", now.isoformat())
        await redis_client.set("cycle:next", next_update(now, minutes).isoformat())
        await redis_client.set("cycle:minutes", minutes)
        await run_update(settings, redis_client)
        return True
    finally:
        await redis_client.aclose()


def still_theirs(
    readings: Sequence[SignalReading], agents: Sequence[AgentRow]
) -> list[SignalReading]:
    """Drop downloads of a package its agent no longer claims.

    Readings can wait up to an hour here. One for a package that
    ``clean_listings`` has since taken off the agent would bring the wrong
    downloads straight back.
    """
    packages = {a.id: a.package_names or {} for a in agents}
    return [
        r
        for r in readings
        if r.source not in PACKAGE_SOURCES
        or PACKAGE_SOURCES[r.source] in packages.get(r.agent_id, {})
    ]


async def run_update(settings: Settings, redis_client: Any) -> dict[str, Any]:
    """Ingestion's turn in the burst, then hand over to scoring."""
    out: dict[str, Any] = {}
    readings = await buffer.take_readings(redis_client)
    async with session_factory()() as session:
        agents = await load_admitted_agents(session)
        readings = still_theirs(readings, agents)
        out["signals"] = await write_readings(
            session,
            redis_client,
            readings,
            spike_multiplier=settings.spike_multiplier,
            history_gap=timedelta(minutes=settings.history_gap_minutes),
        )
        await buffer.readings_written(redis_client)
        out["integrity"] = await run_integrity_checks(session, redis_client, settings)
    await buffer.save_agents(redis_client, agents)
    await redis_client.set("cycle:collected", datetime.now(UTC).isoformat())
    log.info("update: %d readings, %d agents, %s", len(readings), len(agents), out)
    return out
