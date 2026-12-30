"""Runs the database window once an hour. See ``scoring.window``."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.interval import IntervalTrigger  # type: ignore[import-untyped]

from scoring.config import Settings, get_settings
from scoring.window import run_window_job


def build_scheduler(
    settings: Settings | None = None, *, first_in_seconds: float = 60
) -> AsyncIOScheduler:
    settings = settings or get_settings()
    scheduler = AsyncIOScheduler(
        # A late window still runs; two never overlap.
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": None}
    )
    scheduler.add_job(
        run_window_job,
        IntervalTrigger(seconds=settings.window_interval_seconds),
        id="database-window",
        next_run_time=datetime.now(UTC) + timedelta(seconds=first_in_seconds),
    )
    return scheduler
