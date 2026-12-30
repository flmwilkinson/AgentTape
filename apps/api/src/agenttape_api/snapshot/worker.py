"""The snapshotter service: ``python -m agenttape_api.snapshot.worker``.

Waits for its turn in the hourly database window, then builds the read
data. ``--now`` builds once and exits.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any

import redis.asyncio as redis_async

from agenttape_api.db.session import session_factory
from agenttape_api.snapshot.build import build
from agenttape_api.telemetry import init as init_telemetry
from agenttape_api.window_worker import serve

log = logging.getLogger(__name__)


def redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://redis:6379/0")


async def handle_window(command: dict[str, Any]) -> dict[str, Any]:
    client = redis_async.from_url(redis_url())
    try:
        async with session_factory()() as session:
            return await build(session, client, full=bool(command.get("full")))
    finally:
        await client.aclose()


def main() -> None:
    init_telemetry("agenttape-snapshotter")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-5s %(name)s :: %(message)s"
    )
    if "--now" in sys.argv:
        print(asyncio.run(handle_window({"full": True})))
        return
    asyncio.run(serve(redis_url(), "snapshot", handle_window))


if __name__ == "__main__":
    main()
