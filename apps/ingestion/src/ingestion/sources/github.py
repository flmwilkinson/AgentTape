"""GitHub ingestors.

Stars, forks and releases are read together every hour, many projects to
a request (see ``github_graphql``). Commits and contributors are daily.
Contributor counts exist only in the REST API, one request per project.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from uuid import UUID

import httpx

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading
from ingestion.sources.github_graphql import ask_about_repos, repository

log = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"
RELEASE_DAYS = 90
FIRST_RELEASES = 20
MOST_RELEASES = 500  # more than any real cadence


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


# ------------------------------------------- stars, forks and releases


class GithubProjectsIngestor(Ingestor):
    """Stars, forks and releases of the last 90 days.

    Looking a project up is most of the cost, so one lookup fetches all
    three: three separate passes used more than GitHub allows at once.
    """

    name: ClassVar[str] = "github_projects"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_STARS
    tier: ClassVar[str] = "medium"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        token = self.settings.github_token
        if not token:
            return await _stars_and_forks_by_rest(self._http, agents)
        cutoff = datetime.now(UTC) - timedelta(days=RELEASE_DAYS)
        answers = await ask_about_repos(
            self._http,
            token,
            agents,
            lambda repo: {
                "repo": repository(repo, f"stargazerCount forkCount {_releases(FIRST_RELEASES)}")
            },
            size=100,
        )
        now = datetime.now(UTC)
        out: list[SignalReading] = []
        for agent_id, a in answers.items():
            if a["repo"]:
                for source, field in (
                    (SignalSource.GITHUB_STARS, "stargazerCount"),
                    (SignalSource.GITHUB_FORKS, "forkCount"),
                ):
                    out.append(SignalReading(agent_id, source, float(a["repo"][field]), now))
        counts = await self._count_releases(token, agents, answers, cutoff)
        for agent_id, n in counts.items():
            out.append(
                SignalReading(
                    agent_id, SignalSource.GITHUB_RELEASES_90D, float(min(MOST_RELEASES, n)), now
                )
            )
        return out

    async def _count_releases(
        self,
        token: str,
        agents: list[AgentRow],
        answers: dict[UUID, dict[str, Any]],
        cutoff: datetime,
    ) -> dict[UUID, int]:
        """Count releases since ``cutoff``. Most projects have a handful, so
        read past the first few only where all of those are recent."""
        counts: dict[UUID, int] = {}
        unfinished = agents
        while unfinished:
            read_to: dict[str, str] = {}
            more: list[AgentRow] = []
            for a in unfinished:
                if a.id not in answers:
                    # Half a count is worse than the last reading.
                    counts.pop(a.id, None)
                    continue
                # A repository that is gone has released nothing.
                page = (answers[a.id]["repo"] or {}).get("releases") or {"nodes": []}
                recent = sum(
                    datetime.fromisoformat(r["createdAt"]) >= cutoff for r in page["nodes"]
                )
                counts[a.id] = counts.get(a.id, 0) + recent
                if (
                    recent
                    and recent == len(page["nodes"])
                    and page["pageInfo"]["hasNextPage"]
                    and counts[a.id] < MOST_RELEASES
                ):
                    read_to[a.github_repo or ""] = page["pageInfo"]["endCursor"]
                    more.append(a)
            unfinished = more
            if unfinished:
                answers = await ask_about_repos(
                    self._http,
                    token,
                    unfinished,
                    lambda repo, after=read_to: {  # type: ignore[misc]
                        "repo": repository(repo, _releases(100, after[repo]))
                    },
                    size=10,
                )
        return counts


def _releases(first: int, after: str | None = None) -> str:
    start = f', after: "{after}"' if after else ""
    newest = f"first: {first}{start}, orderBy: {{field: CREATED_AT, direction: DESC}}"
    fields = "nodes { createdAt } pageInfo { hasNextPage endCursor }"
    return f"releases({newest}) {{ {fields} }}"


async def _stars_and_forks_by_rest(
    http: httpx.AsyncClient, agents: list[AgentRow]
) -> list[SignalReading]:
    """Without a token GraphQL is closed, and REST allows 60 requests an
    hour: enough to try the service out."""
    out: list[SignalReading] = []
    for a in agents:
        if not _split_repo(a.github_repo or ""):
            continue
        try:
            r = await http.get(f"{GITHUB_API}/repos/{a.github_repo}", headers=_auth_headers(None))
        except httpx.HTTPError:
            continue
        if r.status_code in (403, 429):
            break
        if r.status_code != 200:
            continue
        data = r.json()
        now = datetime.now(UTC)
        out.append(
            SignalReading(a.id, SignalSource.GITHUB_STARS, float(data["stargazers_count"]), now)
        )
        out.append(SignalReading(a.id, SignalSource.GITHUB_FORKS, float(data["forks_count"]), now))
    return out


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
