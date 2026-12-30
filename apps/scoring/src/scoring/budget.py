"""Keeps the database inside a monthly budget.

Neon bills for the time its compute is awake, so the bill is
(awake hours x compute size x price) + storage. We know when we wake it
and can add up the first part ourselves; ``decide`` compares the running
total with how much of the month has gone by:

- on pace: run the hourly window
- ahead of pace: run only every ``slow_hours`` until back on pace
- budget used up: stop until next month (collected readings wait in Redis)

This is an estimate. The spending limit set in Neon is the real stop.
"""
from __future__ import annotations

import calendar
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from scoring.config import Settings

STORAGE_KEY = "budget:storage_bytes"
LAST_KEY = "budget:last_window_at"
# Keep a little back for storage growth and rounding.
STOP_AT = 0.97


@dataclass(frozen=True)
class BudgetStatus:
    decision: Literal["run", "slow", "stop"]
    month: str
    budget_usd: float
    spent_usd: float
    storage_usd: float
    compute_usd: float
    projected_usd: float
    awake_hours: float
    windows: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def month_key(now: datetime) -> str:
    return f"budget:{now:%Y-%m}"


def month_elapsed(now: datetime) -> float:
    days = calendar.monthrange(now.year, now.month)[1]
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (now - start).total_seconds() / (days * 86400)


def decide(
    *,
    now: datetime,
    awake_seconds: float,
    windows: int,
    storage_bytes: float,
    last_window_at: float | None,
    settings: Settings,
) -> BudgetStatus:
    compute = awake_seconds / 3600 * settings.neon_compute_units * settings.neon_usd_per_cu_hour
    storage = storage_bytes / 1e9 * settings.neon_usd_per_gb_month
    allowance = max(0.0, settings.neon_monthly_budget_usd - storage)
    elapsed = month_elapsed(now)
    # One day's slack so the first hours of a month aren't "over pace".
    on_pace = compute <= allowance * min(1.0, elapsed + 1 / 30)

    decision: Literal["run", "slow", "stop"] = "run"
    if compute >= allowance * STOP_AT:
        decision = "stop"
    elif not on_pace:
        rested = (
            last_window_at is None
            or now.timestamp() - last_window_at >= settings.window_slow_hours * 3600
        )
        decision = "run" if rested else "slow"
    return BudgetStatus(
        decision=decision,
        month=f"{now:%Y-%m}",
        budget_usd=settings.neon_monthly_budget_usd,
        spent_usd=round(compute + storage, 4),
        storage_usd=round(storage, 4),
        compute_usd=round(compute, 4),
        projected_usd=round(compute / max(elapsed, 1 / 60) + storage, 2),
        awake_hours=round(awake_seconds / 3600, 2),
        windows=windows,
    )


async def read_status(
    redis_client: Any, settings: Settings, now: datetime | None = None
) -> BudgetStatus:
    now = now or datetime.now(UTC)
    usage = await redis_client.hgetall(month_key(now))
    storage = await redis_client.get(STORAGE_KEY)
    last = await redis_client.get(LAST_KEY)
    return decide(
        now=now,
        awake_seconds=float(usage.get("awake_seconds", 0)),
        windows=int(usage.get("windows", 0)),
        storage_bytes=float(storage or 0),
        last_window_at=float(last) if last else None,
        settings=settings,
    )


async def record_window(
    redis_client: Any, settings: Settings, *, started: float, ended: float
) -> None:
    """Add a window's awake time, plus the idle spell before Neon sleeps."""
    key = month_key(datetime.fromtimestamp(started, UTC))
    seconds = max(0.0, ended - started) + settings.neon_idle_seconds
    await redis_client.hincrbyfloat(key, "awake_seconds", seconds)
    await redis_client.hincrby(key, "windows", 1)
    await redis_client.expire(key, 400 * 86400)
    await redis_client.set(LAST_KEY, started)
