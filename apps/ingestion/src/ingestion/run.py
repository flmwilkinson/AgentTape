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
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any

from ingestion.config import get_settings
from ingestion.db import session_factory
from ingestion.sources.base import load_admitted_agents, open_redis
from ingestion.tiers import INGESTOR_BY_NAME, TIERS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s %(name)s :: %(message)s",
)
log = logging.getLogger("ingestion.run")


async def _run(names: list[str]) -> dict[str, Any]:
    """Run sources now and write their readings straight away."""
    settings = get_settings()
    redis_client = await open_redis(settings)
    try:
        async with session_factory()() as session:
            agents = await load_admitted_agents(session)
        out: dict[str, Any] = {"agents": len(agents)}
        for name in names:
            ing = INGESTOR_BY_NAME[name](settings)
            try:
                async with session_factory()() as session:
                    out[name] = await ing.run(session, agents, redis_client)
            except Exception:  # noqa: BLE001 — carry on with the others
                log.exception("ingestor %s failed", name)
                out[name] = {"error": True}
            finally:
                await ing.aclose()
        return out
    finally:
        await redis_client.aclose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ingestion.run")
    targets = [
        *TIERS, "all",
        *sorted(INGESTOR_BY_NAME),
    ]
    parser.add_argument(
        "target",
        choices=targets,
        help="a tier (fast, mentions, medium, slow), 'all', or a source name",
    )
    args = parser.parse_args(argv)

    if args.target == "all":
        names = sorted(INGESTOR_BY_NAME)
    elif args.target in TIERS:
        names = [cls.name for cls in TIERS[args.target]]
    else:
        names = [args.target]
    result = asyncio.run(_run(names))

    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
