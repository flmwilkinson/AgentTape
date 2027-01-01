"""Looking projects up, judging them, and remembering the answer."""
from __future__ import annotations

import json
import re

import httpx
import pytest
from discovery import details, vet
from discovery.config import Settings
from discovery.enums import DiscoverySource
from discovery.review import report
from discovery.scouts.base import Candidate
from discovery.scouts.github_search import KnownProjectsScout

pytestmark = pytest.mark.asyncio

SETTINGS = Settings(github_token="t")


class MemoryRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.kept_for: dict[str, int] = {}
        self.hashes: dict[str, dict[str, str]] = {}

    async def mget(self, keys):
        return [self.kv.get(k) for k in keys]

    async def set(self, k, v, ex):
        self.kv[k], self.kept_for[k] = v, ex

    async def hset(self, k, mapping):
        self.hashes.setdefault(k, {}).update(mapping)

    async def hdel(self, k, *fields):
        for f in fields:
            self.hashes.get(k, {}).pop(f, None)


def _node(repo: str, **more) -> dict:
    return {"nameWithOwner": repo, "name": repo.split("/")[1], "stargazerCount": 100,
            "repositoryTopics": {"nodes": []}, **more}


class Github:
    """Answers GraphQL lookups from a dict and counts the requests."""

    def __init__(self, repos: dict[str, dict]) -> None:
        self.repos = {k.lower(): v for k, v in repos.items()}
        self.requests = 0
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if self.down:
            return httpx.Response(502)
        query = json.loads(request.content)["query"]
        data, errors = {}, []
        for alias, owner, name in re.findall(r'(r\d+): repository\(owner: "(.*?)", name: "(.*?)"', query):
            node = self.repos.get(f"{owner}/{name}")
            data[alias] = node
            if node is None:
                errors.append({"type": "NOT_FOUND", "path": [alias]})
        return httpx.Response(200, json={"data": data, "errors": errors})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def _link(repo: str) -> Candidate:
    """A project we know nothing about but its name."""
    return Candidate(DiscoverySource.HACKER_NEWS, f"1:{repo}", {"full_name": repo, "github_repo": repo})


async def test_a_bare_link_is_looked_up_before_it_is_judged():
    gh = Github({
        "a/nova": _node("a/nova", description="A coding agent for your terminal"),
        "a/lists": _node("a/lists", description="A curated list of AI agents"),
        "a/quiet": _node("a/quiet", description="It does things.",
                         readme={"text": "# Quiet\n\nQuiet is an AI agent that books your travel for you."}),
        "old/name": _node("new/name", description="An autonomous AI agent"),
    })
    r = MemoryRedis()
    links = [_link(x) for x in ("a/nova", "a/lists", "a/quiet", "old/name", "a/deleted")]
    keep = await vet.vet(r, gh.client(), SETTINGS, links)
    assert {c.raw_payload["full_name"] for c in keep} == {"a/nova", "a/quiet", "new/name"}
    nova = keep[0].raw_payload
    assert nova["stargazers_count"] == 100 and nova["listing"]["kind"] == "agent"
    assert all("readme" not in c.raw_payload for c in keep)

    # Everything judged is remembered, under both names of a renamed repo.
    before = gh.requests
    again = [_link(x) for x in ("a/nova", "A/Lists", "old/name", "new/name")]
    assert await vet.vet(r, gh.client(), SETTINGS, again) == []
    assert gh.requests == before


async def test_a_new_hand_checked_answer_takes_effect_at_once(monkeypatch):
    gh = Github({"a/odd": _node("a/odd", description="The lobster way.")})
    r = MemoryRedis()
    assert await vet.vet(r, gh.client(), SETTINGS, [_link("a/odd")]) == []
    known = {"a/odd": {"verdict": "list", "kind": "agent"}}
    monkeypatch.setattr("discovery.listing.known_projects", lambda: known)
    monkeypatch.setattr(vet, "known_projects", lambda: known)
    assert len(await vet.vet(r, gh.client(), SETTINGS, [_link("a/odd")])) == 1


async def test_nothing_is_decided_while_github_is_down(monkeypatch):
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(details.asyncio, "sleep", no_sleep)
    gh = Github({"a/nova": _node("a/nova", description="A coding agent")})
    gh.down = True
    r = MemoryRedis()
    assert await vet.vet(r, gh.client(), SETTINGS, [_link("a/nova")]) == []
    assert r.kv == {}
    gh.down = False
    assert len(await vet.vet(r, gh.client(), SETTINGS, [_link("a/nova")])) == 1


async def test_popular_unclear_projects_go_to_a_person():
    gh = Github({
        "a/claw": _node("a/claw", description="The lobster way for agents.", stargazerCount=30_000),
        "a/tiny": _node("a/tiny", description="The lobster way for agents.", stargazerCount=30),
        "a/redis": _node("a/redis", description="A fast cache.", stargazerCount=30_000),
    })
    r = MemoryRedis()
    assert await vet.vet(r, gh.client(), SETTINGS, [_link(x) for x in gh.repos]) == []
    assert list(r.hashes[vet.REVIEW]) == ["a/claw"]
    text = report({"HackerAI": json.dumps({"tokens": 5e9, "why": "name not checked yet"})},
                  r.hashes[vet.REVIEW], {"ego.app": json.dumps({"rank": 44077, "title": "ego", "why": "?"})})
    assert "HackerAI: 5.0bn tokens" in text and "a/claw: 30,000 stars" in text
    assert "ego.app: no. 44,077 in the world" in text


async def test_foundation_models_pass_and_things_without_a_repo_dont():
    fm = Candidate(DiscoverySource.MANUAL, "m", {"entity_kind": "foundation_model", "name": "m"})
    pkg = Candidate(DiscoverySource.NPM, "p", {"name": "p", "description": "An AI agent"})
    assert await vet.vet(MemoryRedis(), Github({}).client(), SETTINGS, [fm, pkg]) == [fm]


async def test_the_hand_checked_list_is_looked_up_by_name(monkeypatch):
    monkeypatch.setattr(
        "discovery.scouts.github_search.known_projects",
        lambda: {"a/nova": {"verdict": "list", "kind": "agent"},
                 "a/lists": {"verdict": "no", "kind": "reading list"}},
    )
    gh = Github({"a/nova": _node("A/Nova", description="x")})
    scout = KnownProjectsScout(SETTINGS, http=gh.client())
    assert [c.source_id async for c in scout.discover()] == ["A/Nova"]


async def test_details_come_in_batches_and_odd_names_are_skipped():
    gh = Github({f"o/r{n}": _node(f"o/r{n}") for n in range(120)})
    out = await details.fetch(gh.client(), SETTINGS, [*(f"o/r{n}" for n in range(120)), 'x/y"}{'])
    assert gh.requests == 3 and len(out) == 120


async def test_readme_opening_skips_badges_and_menus():
    text = """<p align="center"><img src="logo.png"></p>

# Nova

[![CI](https://x/badge.svg)](https://x) [![npm](https://y/b.svg)](https://y)

[Docs](https://d) | [Discord](https://e) | [Blog](https://f) | [中文](README.zh.md)

**Nova** is a [coding agent](https://n) that lives in your terminal.
"""
    assert details.opening(text) == "Nova is a coding agent that lives in your terminal."
