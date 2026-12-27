"""GitHub scouts: the daily sweep, new projects, and the hand-checked list.

These used to be 21 narrow searches reading 30 results each, cut off
after 200 results in all, so the later ones never ran. On 27 December
2026, 62 of about 350 popular agent projects were listed. The sweep reads
every result instead. GitHub returns at most 1,000 per search, so it
walks down by star count: read 1,000, then ask for projects with no more
stars than the last one.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import httpx

from discovery import details
from discovery.enums import DiscoverySource
from discovery.listing import known_projects
from discovery.scouts.base import Candidate, Scout

log = logging.getLogger(__name__)

SEARCH = "https://api.github.com/search/repositories"
PER_PAGE = 100
MAX_PAGES = 10  # GitHub's limit of 1,000 results
# GitHub allows 30 searches a minute and ingestion shares the allowance.
PAUSE_SECONDS = 4.0

# (what to look for, fewest stars). One word finds nearly everything: of
# 60 well-known agents on 27 December 2026, all but the ones that aren't
# agents mention "agent" somewhere, a few of them only in the readme.
SWEEPS: list[tuple[str, int]] = [
    ("agent in:name,description,topics", 500),
    ("agent in:readme", 2000),
    ("mcp in:name,description,topics", 500),
    ("assistant in:name,description,topics", 2000),
]
# (what to look for, created in the last N days, fewest stars)
NEW: list[tuple[str, int, int]] = [
    ("agent in:name,description,topics", 7, 10),
    ("agent in:name,description,topics", 30, 50),
    ("mcp in:name,description,topics", 7, 20),
]


class _GithubScout(Scout):
    pause: float = PAUSE_SECONDS

    async def _search(self, q: str, page: int) -> dict[str, Any]:
        """One page. Waits out the rate limit rather than skipping a page."""
        headers = {"Accept": "application/vnd.github+json"}
        if self.settings.github_token:
            headers["Authorization"] = f"Bearer {self.settings.github_token}"
        params: dict[str, str | int] = {
            "q": q, "sort": "stars", "order": "desc", "per_page": PER_PAGE, "page": page,
        }
        wait = self.pause
        for attempt in range(5):
            await asyncio.sleep(wait)
            try:
                r = await self._http.get(SEARCH, params=params, headers=headers)
            except httpx.TransportError as e:
                wait = 15.0 * (attempt + 1) if self.pause else 0.0
                log.info("github search: %r, waiting %.0fs", e, wait)
                continue
            if r.status_code == 200:
                data: dict[str, Any] = r.json()
                return data
            wait = _wait(r, attempt) if self.pause else 0.0
            log.info("github search returned %d, waiting %.0fs", r.status_code, wait)
        raise httpx.HTTPError(f"github search failed: {q!r} page {page}")

    async def _all(self, q: str, floor: int) -> AsyncIterator[Candidate]:
        """Every result for ``q`` with at least ``floor`` stars."""
        ceiling: int | None = None
        while True:
            stars = f"{floor}..{ceiling}" if ceiling is not None else f">={floor}"
            last: int | None = None
            for page in range(1, MAX_PAGES + 1):
                items = (await self._search(f"{q} stars:{stars}", page)).get("items") or []
                for repo in items:
                    last = repo.get("stargazers_count") or 0
                    yield _candidate(repo, q)
                if len(items) < PER_PAGE:
                    return
            if last is None or last <= floor:
                return
            # Step below only when a whole 1,000 shared one star count.
            ceiling = last if last != ceiling else last - 1


class GithubNewScout(_GithubScout):
    """Projects created lately that people have started to notice."""

    name: ClassVar[str] = "github_new"
    interval_seconds: ClassVar[int] = 30 * 60

    async def discover(self) -> AsyncIterator[Candidate]:
        for q, days, floor in NEW:
            since = (datetime.now(UTC) - timedelta(days=days)).date().isoformat()
            async for c in self._all(f"{q} created:>={since}", floor):
                yield c


class GithubSweepScout(_GithubScout):
    """Every established project that mentions agents, once a day."""

    name: ClassVar[str] = "github_sweep"
    interval_seconds: ClassVar[int] = 24 * 60 * 60

    async def discover(self) -> AsyncIterator[Candidate]:
        started = time.monotonic()
        for q, floor in SWEEPS:
            n = 0
            async for c in self._all(q, floor):
                n += 1
                yield c
            log.info("sweep %r: %d projects", q, n)
        log.info("sweep done in %.0f min", (time.monotonic() - started) / 60)


class KnownProjectsScout(_GithubScout):
    """The hand-checked list, looked up by name so no search can miss it."""

    name: ClassVar[str] = "known_projects"
    interval_seconds: ClassVar[int] = 24 * 60 * 60

    async def discover(self) -> AsyncIterator[Candidate]:
        if not self.settings.github_token:
            return
        repos = [r for r, answer in known_projects().items() if answer["verdict"] == "list"]
        for repo, d in (await details.fetch(self._http, self.settings, repos)).items():
            if d is None:
                log.warning("known project %s is gone from GitHub", repo)
                continue
            if d["full_name"].lower() != repo:
                log.warning("known project %s is now %s; add the new name", repo, d["full_name"])
            yield Candidate(DiscoverySource.GITHUB, d["full_name"], d)


def _wait(r: httpx.Response, attempt: int) -> float:
    if after := r.headers.get("retry-after"):
        return min(float(after), 120.0)
    if r.headers.get("x-ratelimit-remaining") == "0":
        reset = float(r.headers.get("x-ratelimit-reset") or 0) - time.time()
        return min(max(reset, 1.0) + 1.0, 120.0)
    return 15.0 * (attempt + 1)


def _candidate(repo: dict[str, Any], q: str) -> Candidate:
    return Candidate(
        source=DiscoverySource.GITHUB,
        source_id=repo["full_name"],
        raw_payload={
            **{
                k: repo.get(k)
                for k in (
                    "name", "full_name", "description", "html_url", "homepage",
                    "stargazers_count", "forks_count", "topics", "language",
                    "pushed_at", "created_at", "archived", "disabled", "fork",
                )
            },
            "license": (repo.get("license") or {}).get("spdx_id"),
            "discovered_query": q,
        },
    )
