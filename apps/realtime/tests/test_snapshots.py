"""Snapshots are built from the API's answers, never from the database."""
from __future__ import annotations

import httpx
import pytest
from realtime import snapshots

SCORE = {
    "agent_score": 72.5,
    "adoption": 70.0,
    "quality": None,
    "momentum": 50.0,
    "community": 60.0,
    "efficiency": None,
    "manipulation_resistance": 1.0,
    "computed_at": "2027-01-05T12:00:00+00:00",
    "delta_24h": 0.4,
}


def _agent(slug: str) -> dict:
    return {
        "id": f"id-{slug}",
        "slug": slug,
        "name": slug,
        "description": None,
        "discovered_at": "2026-05-01T00:00:00+00:00",
        "score": SCORE,
        "facts": {"not": "sent"},
    }


ANSWERS = {
    "/agents/a": _agent("a"),
    "/agents/b": _agent("b"),
    "/events": {
        "items": [
            {
                "id": "e1",
                "kind": "signal_spike",
                "agent_id": "id-a",
                "payload": {"i": 1},
                "created_at": "2027-01-05T12:00:00+00:00",
            }
        ],
        "total": 1,
    },
    "/indexes/tape-100": {
        "id": "i1",
        "slug": "tape-100",
        "name": "TAPE-100",
        "methodology_md": "m",
        "rebalance_frequency": "weekly",
        "members_count": 1,
        "composite_value": 61.2,
        "last_rebalance_at": None,
        "constituents": [{"agent": _agent("a"), "weight": 0.01, "added_at": "x"}],
    },
}


@pytest.fixture(autouse=True)
def asked(monkeypatch) -> list[str]:
    paths: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.raw_path.decode().split("?")[0])
        body = ANSWERS.get(request.url.path)
        return httpx.Response(200, json=body) if body else httpx.Response(404)

    monkeypatch.setattr(
        snapshots,
        "api_client",
        lambda: httpx.AsyncClient(
            base_url="http://api", transport=httpx.MockTransport(answer)
        ),
    )
    return paths


@pytest.mark.asyncio
async def test_ticker_snapshot():
    snap = await snapshots.ticker_snapshot()
    assert (snap["type"], snap["scope"]) == ("snapshot", "ticker")
    assert [e["id"] for e in snap["events"]] == ["e1"]


@pytest.mark.asyncio
async def test_agent_snapshot_carries_score_envelope():
    snap = await snapshots.agent_snapshot("a")
    assert snap is not None
    assert snap["agent"]["slug"] == "a"
    assert set(snap["score"]) == set(snapshots.ENVELOPE)
    assert snap["score"]["agent_score"] == 72.5


@pytest.mark.asyncio
async def test_unknown_names_have_no_snapshot(asked):
    assert await snapshots.agent_snapshot("nope") is None
    assert await snapshots.index_snapshot("nope") is None
    # A visitor's text stays one path segment.
    assert await snapshots.agent_snapshot("../admin/stats") is None
    assert await snapshots.agent_snapshot("..") is None
    assert asked[-2:] == ["/agents/..%2Fadmin%2Fstats", "/agents/-"]


@pytest.mark.asyncio
async def test_index_snapshot_includes_members():
    snap = await snapshots.index_snapshot("tape-100")
    assert snap is not None
    assert snap["index"]["members_count"] == 1
    assert snap["members"] == [
        {"slug": "a", "name": "a", "weight": 0.01, "agent_score": 72.5}
    ]


@pytest.mark.asyncio
async def test_watchlist_snapshot_skips_unknown_and_repeats():
    snap = await snapshots.watchlist_snapshot(["a", "b", "a", "gone"])
    assert [a["slug"] for a in snap["agents"]] == ["a", "b"]
    assert all(set(a["score"]) == set(snapshots.ENVELOPE) for a in snap["agents"])
