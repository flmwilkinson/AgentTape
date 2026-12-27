"""On-connect snapshot frames.

Each WS / SSE endpoint sends one ``snapshot`` frame as the very first
message so the client doesn't have to round-trip to the REST API to
populate state. Snapshots are intentionally compact:

- ticker:    last 50 events
- agent:     header + score envelope
- index:     definition + members + composite + last_rebalance_at
- watchlist: per-slug header + score envelopes

They come from the API's saved copy of the site. This service has no
database connection: every browser that connected or reconnected used to
query Neon, which kept it awake.
"""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

import httpx

from realtime.config import get_settings

ENVELOPE = (
    "agent_score",
    "adoption",
    "quality",
    "momentum",
    "community",
    "manipulation_resistance",
    "computed_at",
)
MAX_WATCHED = 200


def api_client() -> httpx.AsyncClient:
    settings = get_settings()
    return httpx.AsyncClient(
        base_url=settings.api_url,
        timeout=5.0,
        headers={"User-Agent": settings.user_agent},
        trust_env=False,  # an internal host; never through a proxy
    )


async def _get(client: httpx.AsyncClient, path: str, **params: Any) -> Any:
    """The JSON at ``path``, or None if there is no such thing."""
    response = await client.get(path, params=params)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


async def ticker_snapshot(*, limit: int = 50) -> dict[str, Any]:
    async with api_client() as client:
        page = await _get(client, "/events", limit=limit)
    keys = ("id", "kind", "agent_id", "payload", "created_at")
    events = [{k: e[k] for k in keys} for e in page["items"]]
    return {"type": "snapshot", "scope": "ticker", "events": events}


async def agent_snapshot(slug: str) -> dict[str, Any] | None:
    async with api_client() as client:
        agent = await _get(client, f"/agents/{_segment(slug)}")
    if agent is None:
        return None
    return {
        "type": "snapshot",
        "scope": "agent",
        "agent": {"id": agent["id"], **_header(agent)},
        "score": _envelope(agent),
    }


async def index_snapshot(slug: str) -> dict[str, Any] | None:
    async with api_client() as client:
        index = await _get(client, f"/indexes/{_segment(slug)}")
    if index is None:
        return None
    keys = (
        "id",
        "slug",
        "name",
        "methodology_md",
        "rebalance_frequency",
        "members_count",
        "composite_value",
        "last_rebalance_at",
    )
    members = [
        {
            "slug": c["agent"]["slug"],
            "name": c["agent"]["name"],
            "weight": c["weight"],
            "agent_score": c["agent"]["score"]["agent_score"],
        }
        for c in index["constituents"]
    ]
    return {
        "type": "snapshot",
        "scope": "index",
        "index": {k: index[k] for k in keys},
        "members": members,
    }


async def watchlist_snapshot(slugs: Sequence[str]) -> dict[str, Any]:
    wanted = list(dict.fromkeys(slugs))[:MAX_WATCHED]
    async with api_client() as client:
        found = await asyncio.gather(
            *(_get(client, f"/agents/{_segment(slug)}") for slug in wanted)
        )
    agents = [{**_header(a), "score": _envelope(a)} for a in found if a is not None]
    return {"type": "snapshot", "scope": "watchlist", "agents": agents}


def _segment(slug: str) -> str:
    """A slug typed by a visitor, safe to put in a path."""
    return quote(slug, safe="") if slug.strip(".") else "-"


def _header(agent: dict[str, Any]) -> dict[str, Any]:
    return {k: agent[k] for k in ("slug", "name", "description", "discovered_at")}


def _envelope(agent: dict[str, Any]) -> dict[str, Any]:
    return {k: agent["score"][k] for k in ENVELOPE}
