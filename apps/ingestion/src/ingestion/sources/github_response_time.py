"""github_first_response_hours_30d — maintainer responsiveness.

A more honest quality signal than close-rate: median hours between
issue creation and the first non-OP comment, across issues opened in
the past 30 days. Catches projects that close stale issues by bot
(high close-rate, low actual responsiveness).

The raw value is hours-to-first-response (lower is better). Scoring
inverts it via a special case in compute.scaled() — anchor 24h ↔ 50,
zero hours ↔ 100, > 7 days ↔ 0.

Daily: each request covers 20 repositories and costs 6 credits, about
1,200 of the 5,000 hourly credits for the whole list.
"""
from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading
from ingestion.sources.github_graphql import ask_about_repos

ISSUES = 30
COMMENTS = 30
# Fewer answered issues than this make a wildly variable median.
MIN_ANSWERED = 3


class GithubFirstResponseHours30dIngestor(Ingestor):
    name: ClassVar[str] = "github_first_response_hours_30d"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_FIRST_RESPONSE_HOURS_30D
    tier: ClassVar[str] = "slow"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        token = self.settings.github_token
        if not token:
            return []
        since = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%d")

        def questions(repo: str) -> dict[str, str]:
            search = f"repo:{repo} is:issue created:>={since} sort:created-desc"
            person = "author { login __typename }"
            return {
                "issues": f'search(type: ISSUE, first: {ISSUES}, query: "{search}") '
                f"{{ nodes {{ ... on Issue {{ createdAt {person} "
                f"comments(first: {COMMENTS}) {{ nodes {{ createdAt {person} }} }} }} }} }}"
            }

        answers = await ask_about_repos(self._http, token, agents, questions, size=20)
        now = datetime.now(UTC)
        out: list[SignalReading] = []
        for agent_id, a in answers.items():
            hours = _median_response_hours((a["issues"] or {}).get("nodes") or [])
            if hours is not None:
                out.append(
                    SignalReading(
                        agent_id=agent_id, source=self.source, value=hours, captured_at=now
                    )
                )
        return out


def _median_response_hours(issues: list[dict[str, Any]]) -> float | None:
    waits = [w for w in map(_first_reply_hours, issues) if w is not None]
    return float(statistics.median(waits)) if len(waits) >= MIN_ANSWERED else None


def _first_reply_hours(issue: dict[str, Any]) -> float | None:
    """Hours until someone other than the author replied.

    Bots don't count: many projects have one that posts within seconds,
    which would pin the response time near zero.
    """
    if not issue:
        return None
    author = (issue.get("author") or {}).get("login", "").lower()
    for c in issue["comments"]["nodes"]:
        who = c.get("author") or {}
        login = who.get("login", "").lower()
        if not login or login == author:
            continue
        if who.get("__typename") == "Bot" or login.endswith("[bot]"):
            continue
        waited = datetime.fromisoformat(c["createdAt"]) - datetime.fromisoformat(issue["createdAt"])
        return max(0.0, waited.total_seconds() / 3600.0)
    return None
