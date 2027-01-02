"""GitHub ingestors.

When ``GITHUB_TOKEN`` is set we batch up to 100 repos per GraphQL query,
which is the only realistic way to keep the FAST tier under 5 min for
hundreds of agents. Without a token we fall back to the REST endpoints
for stars/forks (slower, lower rate limit). Contributor counts exist
only in REST, one request per repository, so they are collected daily.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import httpx

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading
from ingestion.sources.github_graphql import ask_about_repos, repository

log = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


def _split_repo(full_name: str) -> tuple[str, str] | None:
    if not full_name or "/" not in full_name:
        return None
    owner, repo = full_name.split("/", 1)
    return owner, repo


def _auth_headers(token: str | None) -> dict[str, str]:
    h = {"Accept": "application/vnd.github+json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


# --------------------------------------------------------------- stars


class GithubStarsIngestor(Ingestor):
    name: ClassVar[str] = "github_stars"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_STARS
    tier: ClassVar[str] = "fast"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        repos = [(a, _split_repo(a.github_repo or "")) for a in agents]
        targets = [(a, owner_repo) for a, owner_repo in repos if owner_repo]
        if not targets:
            return []

        if self.settings.github_token:
            return await _one_field(
                self._http, self.settings.github_token, agents, "stargazerCount", self.source
            )
        return await _rest_per_repo(
            self._http, targets, "stargazers_count", SignalSource.GITHUB_STARS
        )


# --------------------------------------------------------------- forks


class GithubForksIngestor(Ingestor):
    name: ClassVar[str] = "github_forks"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_FORKS
    tier: ClassVar[str] = "medium"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        repos = [
            (a, _split_repo(a.github_repo or ""))
            for a in agents
            if a.github_repo
        ]
        targets = [(a, t) for a, t in repos if t]
        if not targets:
            return []
        if self.settings.github_token:
            return await _one_field(
                self._http, self.settings.github_token, agents, "forkCount", self.source
            )
        return await _rest_per_repo(
            self._http, targets, "forks_count", SignalSource.GITHUB_FORKS
        )


# --------------------------------------------------------- contributors


class GithubContributorsIngestor(Ingestor):
    """Number of contributors (capped at 100, one page of the REST API)."""

    name: ClassVar[str] = "github_contributors"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_CONTRIBUTORS
    tier: ClassVar[str] = "slow"

    async def collect(self, agents: list[AgentRow], redis_client: Any) -> dict[str, int]:
        from ingestion.queue import unread_first

        ordered = await unread_first(redis_client, agents, self.source.value)
        return await super().collect(ordered, redis_client)

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        targets = [(a, t) for a in agents if (t := _split_repo(a.github_repo or ""))]
        headers = _auth_headers(self.settings.github_token)
        slots = asyncio.Semaphore(4)
        out: list[SignalReading] = []
        refused = False

        async def one(a: AgentRow, owner: str, repo: str) -> None:
            nonlocal refused
            async with slots:
                if refused:
                    return
                try:
                    r = await self._http.get(
                        f"{GITHUB_API}/repos/{owner}/{repo}/contributors",
                        params={"per_page": 100, "anon": "true"},
                        headers=headers,
                    )
                except httpx.HTTPError as e:
                    log.warning("contributors fetch failed for %s: %s", a.github_repo, e)
                    return
            if r.status_code == 429 or r.headers.get("x-ratelimit-remaining") == "0":
                refused = True
            if r.status_code != 200:
                return
            data = r.json()
            out.append(
                SignalReading(
                    agent_id=a.id,
                    source=SignalSource.GITHUB_CONTRIBUTORS,
                    value=float(len(data) if isinstance(data, list) else 0),
                    captured_at=datetime.now(UTC),
                )
            )

        await asyncio.gather(*(one(a, *t) for a, t in targets))
        if refused:
            log.warning("contributors: GitHub limit reached, got %d of %d", len(out), len(targets))
        return out


# ----------------------------------------------------- commits in 7 days


class GithubCommits7dIngestor(Ingestor):
    name: ClassVar[str] = "github_commits_7d"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_COMMITS_7D
    tier: ClassVar[str] = "slow"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        token = self.settings.github_token
        if not token:
            return []
        since = (datetime.now(UTC) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        history = f'history(since: "{since}") {{ totalCount }}'

        def questions(repo: str) -> dict[str, str]:
            branch = f"defaultBranchRef {{ target {{ ... on Commit {{ {history} }} }} }}"
            return {"repo": repository(repo, branch)}

        answers = await ask_about_repos(self._http, token, agents, questions)
        now = datetime.now(UTC)
        out: list[SignalReading] = []
        for agent_id, a in answers.items():
            branch = (a["repo"] or {}).get("defaultBranchRef")
            if not branch:  # gone, or an empty repository
                continue
            out.append(
                SignalReading(
                    agent_id=agent_id,
                    source=self.source,
                    # 100 was the most the old method could count.
                    value=float(min(100, branch["target"]["history"]["totalCount"])),
                    captured_at=now,
                )
            )
        return out


# ---------------------------------------------------------------- shared


async def _rest_per_repo(
    http: httpx.AsyncClient,
    targets: list[tuple[AgentRow, tuple[str, str]]],
    field: str,
    source: SignalSource,
) -> list[SignalReading]:
    out: list[SignalReading] = []
    semaphore = asyncio.Semaphore(8)

    async def fetch_one(a: AgentRow, owner_repo: tuple[str, str]) -> None:
        owner, repo = owner_repo
        async with semaphore:
            try:
                r = await http.get(
                    f"{GITHUB_API}/repos/{owner}/{repo}",
                    headers={"Accept": "application/vnd.github+json"},
                )
            except httpx.HTTPError:
                return
        if r.status_code != 200:
            return
        data = r.json()
        if field not in data:
            return
        out.append(
            SignalReading(
                agent_id=a.id,
                source=source,
                value=float(data[field] or 0),
                captured_at=datetime.now(UTC),
            )
        )

    await asyncio.gather(*(fetch_one(a, t) for a, t in targets))
    return out


async def _one_field(
    http: httpx.AsyncClient,
    token: str,
    agents: list[AgentRow],
    field: str,
    source: SignalSource,
) -> list[SignalReading]:
    answers = await ask_about_repos(
        http, token, agents, lambda repo: {"repo": repository(repo, field)}, size=100
    )
    now = datetime.now(UTC)
    return [
        SignalReading(
            agent_id=agent_id, source=source, value=float(a["repo"][field]), captured_at=now
        )
        for agent_id, a in answers.items()
        if a["repo"]
    ]
