"""What a person should look at: ``python -m discovery.review``.

Two lists the daily jobs keep in Redis, so this never wakes the database:

- busy apps on OpenRouter that we can't match to a listing. An agent
  people use a lot and we don't list shows up here first;
- projects with 10,000 or more stars that seem to be about agents but
  don't clearly say they are one.

To settle one, add it to ``known_projects.json`` (projects) or to
ingestion's ``openrouter_apps.json`` (apps) and deploy.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import redis.asyncio as redis_async

from discovery.config import get_settings
from discovery.vet import REVIEW

APPS = "review:apps"  # written by ingestion.sources.openrouter_usage


def report(apps: dict[str, str], projects: dict[str, str]) -> str:
    def rows(found: dict[str, str], key: str) -> list[tuple[str, dict[str, Any]]]:
        read = [(name, json.loads(v)) for name, v in found.items()]
        return sorted(read, key=lambda x: -(x[1].get(key) or 0))

    out = [f"Busy OpenRouter apps without a listing ({len(apps)})"]
    out += [
        f"  {name}: {(d.get('tokens') or 0) / 1e9:,.1f}bn tokens in 30 days, {d.get('why')}"
        for name, d in rows(apps, "tokens")
    ]
    out += ["", f"Popular projects that need a decision ({len(projects)})"]
    out += [
        f"  {name}: {d.get('stars') or 0:,} stars. {(d.get('description') or '')[:100]}"
        for name, d in rows(projects, "stars")
    ]
    return "\n".join(out)


async def main() -> None:
    client: Any = redis_async.from_url(get_settings().redis_url, decode_responses=True)
    try:
        print(report(await client.hgetall(APPS), await client.hgetall(REVIEW)))
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
