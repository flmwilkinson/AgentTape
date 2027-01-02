"""github_issue_close_rate_30d — maintainer responsiveness as a quality signal.

Issues closed in the last 30 days per 100 opened. 100 or more means the
project is keeping up; under 50 means it is falling behind however many
stars it has. Capped at 200: closing twice as many as arrive is "very
responsive", not infinitely better.

A project with no new issues in 30 days has nothing to keep up with, so
there is no rate to report. Until January 2027 it was given 100, which
scores an average 50: a made-up mark that six in ten projects shared.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import ClassVar

from ingestion.enums import SignalSource
from ingestion.sources.base import NO_DATA, AgentRow, Ingestor, SignalReading
from ingestion.sources.github_graphql import ask_about_repos


class GithubIssueCloseRate30dIngestor(Ingestor):
    name: ClassVar[str] = "github_issue_close_rate_30d"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_ISSUE_CLOSE_RATE_30D
    tier: ClassVar[str] = "slow"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        token = self.settings.github_token
        if not token:
            return []
        since = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%d")

        def questions(repo: str) -> dict[str, str]:
            return {
                "opened": _count(f"repo:{repo} is:issue created:>={since}"),
                "closed": _count(f"repo:{repo} is:issue closed:>={since}"),
            }

        answers = await ask_about_repos(self._http, token, agents, questions)
        now = datetime.now(UTC)
        return [
            SignalReading(
                agent_id=agent_id,
                source=self.source,
                value=_close_rate(a["opened"]["issueCount"], a["closed"]["issueCount"]),
                captured_at=now,
            )
            for agent_id, a in answers.items()
            if a["opened"] and a["closed"]
        ]


def _count(search: str) -> str:
    return f'search(type: ISSUE, query: "{search}") {{ issueCount }}'


def _close_rate(opened: int, closed: int) -> float:
    if opened == 0:
        return NO_DATA
    return min(2.0, closed / opened) * 100.0
