"""Scout parsing tests.

Each scout gets a fake httpx transport that returns canned API responses.
We verify the scout produces well-formed Candidate objects with the right
``source``, ``source_id``, and key payload fields. No network.

Live recording-based tests live in ``test_scouts_live.py`` and use VCR
cassettes — they are tagged ``@pytest.mark.live`` and skipped by default.
"""
from __future__ import annotations

import json

import httpx
import pytest
from discovery.config import Settings
from discovery.enums import DiscoverySource
from discovery.scouts import github_search
from discovery.scouts.arxiv_scout import ArxivScout
from discovery.scouts.github_search import GithubNewScout, GithubSweepScout
from discovery.scouts.hn_firehose import HNFirehoseScout
from discovery.scouts.mcp_registries import MCPRegistriesScout
from discovery.scouts.package_search import PackageSearchScout

pytestmark = pytest.mark.asyncio


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"User-Agent": "test"},
        follow_redirects=True,
    )


async def _collect(scout) -> list:
    out = []
    async for c in scout.discover():
        out.append(c)
    return out


# ---------------------------------------------------------------- github


def _repo(name: str, stars: int, **more) -> dict:
    return {"full_name": name, "name": name.split("/")[1], "stargazers_count": stars,
            "description": "An AI agent", "topics": ["ai-agent"],
            "license": {"spdx_id": "MIT"}, **more}


async def test_sweep_walks_past_githubs_thousand_result_limit(monkeypatch):
    """Every project is read, however many there are."""
    monkeypatch.setattr(github_search, "SWEEPS", [("agent in:name", 500)])
    monkeypatch.setattr(GithubSweepScout, "pause", 0.0)
    # 2,350 projects; 300 of them share one star count across a boundary.
    counts = [10_000 - n for n in range(900)] + [9_050] * 300 + [9_000 - n for n in range(1150)]
    repos = [_repo(f"o/r{n}", s) for n, s in enumerate(sorted(counts, reverse=True))]

    def handler(request: httpx.Request) -> httpx.Response:
        q, page = request.url.params["q"], int(request.url.params["page"])
        assert page <= 10
        stars = q.split("stars:")[1]
        low, high = (stars[2:], 10**9) if stars[0] == ">" else stars.split("..")
        hits = [r for r in repos if int(low) <= r["stargazers_count"] <= int(high)]
        return httpx.Response(200, json={"items": hits[(page - 1) * 100 : page * 100]})

    scout = GithubSweepScout(Settings(), http=_client(handler))
    cands = await _collect(scout)
    await scout.aclose()
    assert {c.source_id for c in cands} == {r["full_name"] for r in repos}
    assert cands[0].raw_payload["license"] == "MIT"
    assert "archived" in cands[0].raw_payload  # the judge needs it


async def test_search_waits_out_a_rate_limit_and_a_dropped_connection(monkeypatch):
    monkeypatch.setattr(github_search, "NEW", [("agent", 7, 10)])
    monkeypatch.setattr(GithubNewScout, "pause", 0.0)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(403, json={"message": "API rate limit exceeded"})
        if calls == 2:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"items": [_repo("a/b", 20)]})

    scout = GithubNewScout(Settings(), http=_client(handler))
    assert [c.source_id for c in await _collect(scout)] == ["a/b"]
    await scout.aclose()


async def test_a_failed_search_keeps_what_was_found(monkeypatch):
    monkeypatch.setattr(github_search, "SWEEPS", [("agent", 500)])
    monkeypatch.setattr(GithubSweepScout, "pause", 0.0)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["page"] == "1":
            return httpx.Response(200, json={"items": [_repo(f"o/r{n}", 900) for n in range(100)]})
        return httpx.Response(500)

    scout = GithubSweepScout(Settings(), http=_client(handler))
    assert [len(b) async for b in scout.batches(size=40)] == [40, 40, 20]
    await scout.aclose()


# --------------------------------------------------------------- mcp


async def test_mcp_registries_yields_from_both_official_and_glama():
    settings = Settings()

    def handler(request: httpx.Request) -> httpx.Response:
        if "registry.modelcontextprotocol.io" in request.url.host:
            return httpx.Response(
                200,
                json={
                    "servers": [
                        {
                            "server": {
                                "name": "io.github.x/filesystem",
                                "description": "MCP filesystem server",
                                "repository": {
                                    "url": "https://github.com/modelcontextprotocol/servers.git",
                                    "source": "github",
                                },
                            },
                            "_meta": {},
                        }
                    ],
                    "metadata": {"nextCursor": None},
                },
            )
        if "glama.ai" in request.url.host:
            return httpx.Response(
                200,
                json={
                    "servers": [
                        {
                            "slug": "github-server",
                            "name": "GitHub MCP",
                            "description": "GitHub MCP server",
                            "tags": ["dev"],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    scout = MCPRegistriesScout(settings, http=_client(handler))
    cands = await _collect(scout)
    await scout.aclose()

    sids = {c.source_id for c in cands}
    assert "official:io.github.x/filesystem" in sids
    official = next(c for c in cands if c.source_id.startswith("official:"))
    assert official.raw_payload["github_repo"] == "modelcontextprotocol/servers"
    assert "glama:github-server" in sids


# --------------------------------------------------------------- hn


async def test_hn_firehose_extracts_github_repos_and_requires_agent_keywords():
    settings = Settings()

    payload = {
        "hits": [
            {
                "objectID": "111",
                "title": "Show HN: A new browser-use agent",
                "url": "https://github.com/foo/browser-agent",
                "story_text": "We built an autonomous agent that uses tools.",
                "points": 200,
                "num_comments": 50,
                "created_at": "2026-04-30T10:00:00Z",
            },
            {
                "objectID": "222",
                "title": "Random post",
                "url": "https://github.com/foo/random-thing",
                "story_text": "Just a regular CRUD app.",
            },
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    scout = HNFirehoseScout(settings, http=_client(handler))
    cands = await _collect(scout)
    await scout.aclose()

    sids = {c.source_id for c in cands}
    assert any("foo/browser-agent" in s for s in sids)
    assert all("foo/random-thing" not in s for s in sids)


# --------------------------------------------------------------- arxiv


async def test_arxiv_scout_emits_referenced_repos_not_papers():
    """Papers aren't runnable artifacts, so only the linked repo is a
    candidate (the promoter rejects artifact-less candidates too)."""
    settings = Settings()

    atom = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2604.01234</id>
        <title>Toolformer: a new agent framework</title>
        <summary>We release a new agent framework. Code: https://github.com/example/toolformer .</summary>
        <published>2026-04-30T00:00:00Z</published>
        <link href="http://arxiv.org/abs/2604.01234"/>
      </entry>
    </feed>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=atom)

    scout = ArxivScout(settings, http=_client(handler))
    cands = await _collect(scout)
    await scout.aclose()

    sids = {c.source_id for c in cands}
    assert "2604.01234" not in sids
    assert "example/toolformer" in sids


# -------------------------------------------------------- package_search


async def test_package_search_npm_and_pypi():
    settings = Settings()

    def handler(request: httpx.Request) -> httpx.Response:
        if "registry.npmjs.org" in request.url.host:
            return httpx.Response(
                200,
                json={
                    "objects": [
                        {
                            "package": {
                                "name": "agentic-toolkit",
                                "description": "Agentic toolkit for browsers",
                                "version": "0.1.0",
                                "keywords": ["agent", "ai"],
                                "links": {
                                    "repository": "https://github.com/foo/agentic-toolkit"
                                },
                            }
                        }
                    ]
                },
            )
        if "pypi.org" in request.url.host:
            return httpx.Response(
                200,
                json={
                    "info": {
                        "summary": "An agent",
                        "version": "1.0",
                        "license": "MIT",
                        "home_page": "https://github.com/foo/crewai",
                        "project_urls": {
                            "Source": "https://github.com/foo/crewai"
                        },
                    }
                },
            )
        return httpx.Response(404)

    scout = PackageSearchScout(settings, http=_client(handler))
    cands = await _collect(scout)
    await scout.aclose()

    by_source = {c.source: c for c in cands}
    assert DiscoverySource.NPM in by_source
    assert by_source[DiscoverySource.NPM].source_id == "agentic-toolkit"
    assert any(c.source == DiscoverySource.PYPI for c in cands)


# ---------------------------------------------------------------- payload


async def test_candidate_payload_is_json_serializable(monkeypatch):
    """Payloads round-trip through JSON because base.py stores them as JSONB."""
    monkeypatch.setattr(GithubNewScout, "pause", 0.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [_repo("x/y", 50)]})

    scout = GithubNewScout(Settings(), http=_client(handler))
    cands = await _collect(scout)
    await scout.aclose()
    assert cands
    for c in cands:
        json.dumps(c.raw_payload)  # would raise on a non-serializable type
