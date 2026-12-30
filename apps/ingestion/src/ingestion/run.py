"""CLI for the ingestion service.

Two modes:

    python -m ingestion.run [tier|source]       — one-shot
    python -m ingestion.scheduler                — daemon mode

The daemon path is ``ingestion.scheduler.__main__`` (``python -m
ingestion.scheduler``); ``run.py`` is the one-shot path.

Examples:

    python -m ingestion.run fast
    python -m ingestion.run github_stars
    python -m ingestion.run all
    python -m ingestion.run flush

Collecting only fills the Redis queue. ``flush`` does what the hourly
database window does: store the queue and run the manipulation checks.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any

from ingestion.config import get_settings
from ingestion.scheduler import run_tier
from ingestion.tiers import INGESTOR_BY_NAME, TIERS, TierName
from ingestion.window import handle_window

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s %(name)s :: %(message)s",
)
log = logging.getLogger("ingestion.run")


async def _run_one_source(name: str) -> dict[str, Any]:
    return await run_tier(get_settings(), name, [INGESTOR_BY_NAME[name]])


async def _run_one_tier(name: str) -> dict[str, Any]:
    settings = get_settings()
    return await run_tier(settings, name, TIERS[name])


async def _run_all_tiers() -> dict[str, Any]:
    settings = get_settings()
    out = []
    for tier_name, classes in TIERS.items():
        out.append(await run_tier(settings, tier_name, classes))
    return {"tiers": out}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ingestion.run")
    targets = [
        TierName.FAST, TierName.MEDIUM, TierName.SLOW, "all", "flush",
        *sorted(INGESTOR_BY_NAME),
    ]
    parser.add_argument(
        "target",
        choices=targets,
        help="tier ('fast'|'medium'|'slow'), 'all', or a source name",
    )
    args = parser.parse_args(argv)

    if args.target == "flush":
        result = asyncio.run(handle_window({}))
    elif args.target == "all":
        result = asyncio.run(_run_all_tiers())
    elif args.target in TIERS:
        result = asyncio.run(_run_one_tier(args.target))
    else:
        result = asyncio.run(_run_one_source(args.target))

    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
