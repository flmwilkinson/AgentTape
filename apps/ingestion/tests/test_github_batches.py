"""The GitHub collectors that ask about many repositories at once."""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from ingestion.config import Settings
from ingestion.enums import SignalSource
from ingestion.queue import LATEST, STREAM, enqueue, unread_first
from ingestion.sources import github_graphql
from ingestion.sources.base import NO_DATA
from ingestion.sources.github import (
    GithubCommits7dIngestor,
    GithubContributorsIngestor,
    GithubProjectsIngestor,
)
from ingestion.sources.github_issue_velocity import GithubIssueCloseRate30dIngestor
from ingestion.sources.github_response_time import GithubFirstResponseHours30dIngestor

from tests.test_sources import _agent, _client

pytestmark = pytest.mark.asyncio

SETTINGS = Settings(github_token="t")
NOW = datetime.now(UTC)


def _ago(**kw: float) -> str:
    return (NOW - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


class GitHub:
    """Answers each aliased field of a GraphQL query with ``answer(repo, field)``.

    An answer of ``Exception`` breaks the whole request, as a timeout does.
    """

    def __init__(self, answer: Callable[[str, str], Any]) -> None:
        self.answer = answer
        self.sizes: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content)["query"]
        fields = re.split(r"\s(?=[a-z]+\d+: (?:search|repository)\()", query.removeprefix("query {"))
        data: dict[str, Any] = {}
        errors = []
        self.sizes.append(len(fields) - 1)
        for f in fields[1:]:
            alias, body = f.split(": ", 1)
            m = re.search(r"repo:(\S+)", body) or re.search(r'owner: "(.+?)", name: "(.+?)"', body)
            assert m
            found = self.answer("/".join(m.groups()), body)
            if found is Exception:
                return httpx.Response(502, text="<html>timeout</html>")
            if isinstance(found, str):
                errors.append({"type": found, "path": [alias]})
                found = None
            data[alias] = found
        return httpx.Response(200, json={"data": data, **({"errors": errors} if errors else {})})


async def _values(
    cls: type, agents: list, github: Callable, source: SignalSource | None = None
) -> dict[str, float]:
    readings = await cls(SETTINGS, http=_client(github)).fetch(agents)
    names = {a.id: a.github_repo for a in agents}
    source = source or cls.source
    return {names[r.agent_id]: r.value for r in readings if r.source == source}


def _agents(*repos: str) -> list:
    return [_agent(slug=r.replace("/", "-"), github_repo=r) for r in repos]


async def test_close_rate_is_closed_per_hundred_opened():
    issues = {"a/behind": (8, 2), "a/ahead": (2, 50), "a/quiet": (0, 0), "a/tidying": (0, 9)}

    def answer(repo: str, field: str) -> dict[str, int]:
        opened, closed = issues[repo]
        return {"issueCount": opened if "created:>=" in field else closed}

    github = GitHub(answer)
    got = await _values(GithubIssueCloseRate30dIngestor, _agents(*issues), github)
    # Nothing opened means there is no rate, however many were closed.
    assert got == {"a/behind": 25, "a/ahead": 200, "a/quiet": NO_DATA, "a/tidying": NO_DATA}
    assert github.sizes == [8]  # one request for all of them


async def test_a_repository_that_breaks_the_request_costs_only_itself():
    repos = [f"a/r{i}" for i in range(60)]
    github = GitHub(lambda repo, f: Exception if repo == "a/r7" else {"issueCount": 4})
    got = await _values(GithubIssueCloseRate30dIngestor, _agents(*repos), github)
    assert set(got) == set(repos) - {"a/r7"}
    assert max(github.sizes) == 100 and len(github.sizes) < 20


async def test_told_to_slow_down_everyone_waits_then_asks_again():
    project = {"stargazerCount": 9, "forkCount": 1, "releases": {"nodes": []}}
    github = GitHub(lambda repo, f: {"issueCount": 1, **project})
    times: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        times.append(time.monotonic())
        if len(times) == 1:
            return httpx.Response(403, headers={"retry-after": "1"}, json={})
        return github(request)

    repos = [f"a/r{i}" for i in range(250)]
    stars, close = await asyncio.gather(
        _values(GithubProjectsIngestor, _agents(*repos), handler),
        _values(GithubIssueCloseRate30dIngestor, _agents(*repos), handler),
    )
    assert set(stars) == set(close) == set(repos)
    # The few already under way finish; nothing else is sent for a second.
    assert sum(t < times[0] + 0.9 for t in times) <= github_graphql.PARALLEL
    # Full-size groups again: smaller ones would mean more requests.
    assert len(times) == 1 + 5 + 5


async def test_gives_up_when_it_is_only_ever_refused(monkeypatch):
    monkeypatch.setattr(github_graphql, "MAX_WAIT_S", 0.01)
    asked = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        return httpx.Response(429, json={})

    agents = _agents(*(f"a/r{i}" for i in range(4000)))
    assert await _values(GithubProjectsIngestor, agents, handler) == {}
    assert asked < 40


async def test_commits_and_repositories_that_have_none():
    def answer(repo: str, field: str) -> Any:
        if repo == "a/gone":
            return "NOT_FOUND"
        if repo == "a/empty":
            return {"defaultBranchRef": None}
        n = {"a/busy": 700, "a/idle": 0}[repo]
        return {"defaultBranchRef": {"target": {"history": {"totalCount": n}}}}

    github = GitHub(answer)
    agents = [*_agents("a/busy", "a/idle", "a/gone", "a/empty"), _agent(github_repo=None),
              _agent(github_repo='a/b") { id } x: repository(owner: "c')]
    got = await _values(GithubCommits7dIngestor, agents, github)
    assert got == {"a/busy": 100, "a/idle": 0}
    assert github.sizes == [4]  # gone is an answer, so nothing is asked twice


async def test_stars_forks_and_releases_come_from_one_lookup():
    dates = {
        "a/some": [1, 30, 200],
        "a/none": [],
        "a/daily": [i * 0.5 for i in range(170)] + [100, 101],
    }

    def answer(repo: str, field: str) -> Any:
        if repo == "a/gone":
            return "NOT_FOUND"
        first = int(re.search(r"first: (\d+)", field)[1])  # type: ignore[index]
        after = re.search(r'after: "(\d+)"', field)
        start = int(after[1]) if after else 0
        page = dates[repo][start : start + first]
        end = start + len(page)
        return {"stargazerCount": 1200, "forkCount": 34, "releases": {
            "nodes": [{"createdAt": _ago(days=d)} for d in page],
            "pageInfo": {"hasNextPage": end < len(dates[repo]), "endCursor": str(end)},
        }}

    github = GitHub(answer)
    agents = _agents(*dates, "a/gone")
    readings = await GithubProjectsIngestor(SETTINGS, http=_client(github)).fetch(agents)
    assert github.sizes == [4, 1, 1]  # only a/daily needed more than a glance
    got = {(r.source.value, a.github_repo): r.value
           for a in agents for r in readings if r.agent_id == a.id}
    releases = {repo: v for (source, repo), v in got.items() if source == "github_releases_90d"}
    assert releases == {"a/some": 2, "a/none": 0, "a/daily": 170, "a/gone": 0}
    assert got["github_stars", "a/some"] == 1200 and got["github_forks", "a/some"] == 34
    assert ("github_stars", "a/gone") not in got and len(got) == 10


async def test_first_reply_ignores_the_author_and_bots():
    def issue(*replies: tuple[str, str, float]) -> dict[str, Any]:
        opened = NOW - timedelta(days=5)
        return {
            "createdAt": opened.isoformat(),
            "author": {"login": "Asker", "__typename": "User"},
            "comments": {"nodes": [
                {
                    "createdAt": (opened + timedelta(hours=h)).isoformat(),
                    "author": {"login": who, "__typename": kind} if who else None,
                }
                for who, kind, h in replies
            ]},
        }

    bot, own = ("triage", "Bot", 0.01), ("asker", "User", 0.5)
    issues = {
        "a/three": [issue(bot, own, ("m", "User", 2)), issue(("m", "User", 4)),
                    issue(("", "", 1), ("x[bot]", "User", 1), ("m", "User", 30)), issue(bot)],
        "a/two": [issue(("m", "User", 1)), issue(("m", "User", 1)), issue(own)],
        "a/quiet": [],
    }
    github = GitHub(lambda repo, f: {"nodes": issues[repo]})
    got = await _values(GithubFirstResponseHours30dIngestor, _agents(*issues), github)
    assert got == {"a/three": pytest.approx(4)}


async def test_contributors_start_with_agents_never_measured(real_redis):
    agents = _agents("a/known", "a/new", "a/also-known", "a/also-new")
    await real_redis.hset(LATEST, mapping={
        f"{a.id}|github_contributors": "3" for a in agents if "known" in a.github_repo
    })
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json=[{}] * 5)

    stats = await GithubContributorsIngestor(SETTINGS, http=_client(handler)).collect(
        agents, real_redis
    )
    assert stats["written"] == 4
    assert {p.split("/")[3] for p in asked[:2]} == {"new", "also-new"}
    assert await unread_first(real_redis, [], "github_contributors") == []


async def test_contributors_stop_when_the_allowance_runs_out():
    asked = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        return httpx.Response(200, json=[{}], headers={"x-ratelimit-remaining": "0"})

    agents = _agents(*(f"a/r{i}" for i in range(50)))
    readings = await GithubContributorsIngestor(SETTINGS, http=_client(handler)).fetch(agents)
    assert asked == len(readings) <= 4


async def test_no_data_is_stored_but_not_announced(real_redis):
    agent = _agent()
    pubsub = real_redis.pubsub()
    await pubsub.subscribe("events.global")
    from ingestion.sources.base import SignalReading

    def reading(value: float) -> SignalReading:
        return SignalReading(agent.id, GithubIssueCloseRate30dIngestor.source, value, NOW)

    await real_redis.set("signals:seeded", "x")
    for value in (100.0, NO_DATA, NO_DATA):
        await enqueue(real_redis, [reading(value)], {agent.id: agent.slug}, spike_multiplier=2)
    queued = [e["v"] for _, e in await real_redis.xrange(STREAM)]
    assert queued == ["100.0", "-1.0"]
    heard = []
    while (m := await pubsub.get_message(timeout=0.3)) is not None:
        if m["type"] == "message":
            heard.append(json.loads(m["data"])["value"])
    assert heard == [100.0]
