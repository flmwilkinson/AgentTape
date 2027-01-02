"""Ask GitHub about many repositories in one request.

GitHub's ordinary API answers one question about one repository at a
time, 5,000 an hour (30 a minute for search). At 3,800 repositories the
hourly collectors needed more than that, so each run stopped partway and
always at the same place: most agents were never measured at all. The
GraphQL API has its own allowance, and a request covering 50 repositories
costs 1 of its 5,000 hourly credits.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import weakref
from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

import httpx

from ingestion.sources.base import AgentRow

log = logging.getLogger(__name__)

URL = "https://api.github.com/graphql"
PARALLEL = 2
ATTEMPTS = 3
MAX_PAUSES = 3
MAX_WAIT_S = 60.0

_REPO = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
# The repository is gone or closed to us: an answer, not a failure.
_FINAL_ERRORS = {"NOT_FOUND", "FORBIDDEN"}

Answer = dict[str, Any]


def repository(full_name: str, fields: str) -> str:
    owner, name = full_name.split("/", 1)
    return f'repository(owner: "{owner}", name: "{name}") {{ {fields} }}'


async def ask_about_repos(
    http: httpx.AsyncClient,
    token: str,
    agents: Sequence[AgentRow],
    questions: Callable[[str], dict[str, str]],
    *,
    size: int = 50,
) -> dict[UUID, Answer]:
    """Put the same questions to GitHub about every agent's repository.

    ``questions`` turns "owner/name" into {label: GraphQL field}. The
    result maps each agent to {label: answer}, where an answer is None if
    the repository is gone. An agent missing from the result got no
    answer this time, so its last reading should stand.
    """
    answers: dict[UUID, Answer] = {}
    waiting = [a for a in agents if a.github_repo and _REPO.fullmatch(a.github_repo)]
    asked = len(waiting)
    for _ in range(ATTEMPTS):
        if not waiting:
            break
        run = _Run(http, token, questions)
        groups = [waiting[i : i + size] for i in range(0, len(waiting), size)]
        for found in await asyncio.gather(*(run.ask(g) for g in groups)):
            answers.update(found)
        waiting = [a for a in waiting if a.id not in answers]
        if not run.pauses:
            # One slow repository can time out the whole request it is in.
            size = max(1, size // 10)
    if waiting:
        log.warning("github: no answer for %d of %d repositories", len(waiting), asked)
    return answers


class _Gate:
    """Every collector's requests go through one gate: GitHub limits how
    much it does for us at once, whichever collector is asking."""

    def __init__(self) -> None:
        self.slots = asyncio.Semaphore(PARALLEL)
        self._open_at = 0.0

    async def wait(self) -> None:
        left = self._open_at - time.monotonic()
        if left > 0:
            await asyncio.sleep(left)

    def close(self, retry_after: str | None) -> bool:
        """Stop asking for a while. False if it was already closed."""
        if time.monotonic() < self._open_at:
            return False
        wait = float(retry_after) if retry_after and retry_after.isdigit() else MAX_WAIT_S
        self._open_at = time.monotonic() + min(wait, MAX_WAIT_S)
        log.info("github: asked to slow down (retry-after %s)", retry_after)
        return True


_gates: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _Gate] = weakref.WeakKeyDictionary()


class _Run:
    """One pass over the repositories."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        token: str,
        questions: Callable[[str], dict[str, str]],
    ) -> None:
        self._http = http
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self._questions = questions
        self._gate = _gates.setdefault(asyncio.get_running_loop(), _Gate())
        self.pauses = 0

    async def ask(self, agents: Sequence[AgentRow]) -> dict[UUID, Answer]:
        asked = [self._questions(a.github_repo or "") for a in agents]
        query = " ".join(
            f"{label}{i}: {field}" for i, q in enumerate(asked) for label, field in q.items()
        )
        async with self._gate.slots:
            if self.pauses >= MAX_PAUSES:
                return {}
            await self._gate.wait()
            body = await self._post(f"query {{ {query} }}")
        data = body.get("data") or {}
        gone = {
            str(e["path"][0])
            for e in body.get("errors") or []
            if e.get("type") in _FINAL_ERRORS and e.get("path")
        }
        found: dict[UUID, Answer] = {}
        for i, (agent, q) in enumerate(zip(agents, asked, strict=True)):
            if all(data.get(f"{label}{i}") is not None or f"{label}{i}" in gone for label in q):
                found[agent.id] = {label: data.get(f"{label}{i}") for label in q}
        return found

    async def _post(self, query: str) -> dict[str, Any]:
        try:
            r = await self._http.post(URL, json={"query": query}, headers=self._headers)
            if r.status_code in (403, 429):
                self.pauses += self._gate.close(r.headers.get("retry-after"))
                return {}
            body = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError) as e:
            log.info("github: request failed: %s", type(e).__name__)
            return {}
        if not isinstance(body, dict):
            log.info("github: request failed: HTTP %d", r.status_code)
            return {}
        if any(e.get("type") == "RATE_LIMITED" for e in body.get("errors") or []):
            self.pauses += self._gate.close(None)
        return body
