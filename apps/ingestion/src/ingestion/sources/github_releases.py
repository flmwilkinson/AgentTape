"""github_releases_90d — release frequency over the last 90 days.

Stars accumulate forever; release cadence catches projects that look
big-on-paper but have stopped shipping. A repo with 10k stars but no
release in two years is a different proposition from the same repo
shipping every month, and that distinction is what this signal
exposes — feeds the Momentum pillar.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import ClassVar
from uuid import UUID

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading
from ingestion.sources.github_graphql import ask_about_repos, repository

MOST = 500  # more than any real cadence


class GithubReleases90dIngestor(Ingestor):
    name: ClassVar[str] = "github_releases_90d"
    source: ClassVar[SignalSource] = SignalSource.GITHUB_RELEASES_90D
    tier: ClassVar[str] = "medium"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        token = self.settings.github_token
        if not token:
            return []
        cutoff = datetime.now(UTC) - timedelta(days=90)
        # Most projects have a handful, so look at the newest few of each
        # and read on only where all of those are recent.
        page, group = 20, 50
        read_to: dict[str, str] = {}

        def questions(repo: str) -> dict[str, str]:
            after = f', after: "{read_to[repo]}"' if repo in read_to else ""
            newest = f"first: {page}{after}, orderBy: {{field: CREATED_AT, direction: DESC}}"
            fields = "nodes { createdAt } pageInfo { hasNextPage endCursor }"
            return {"repo": repository(repo, f"releases({newest}) {{ {fields} }}")}

        counts: dict[UUID, int] = {}
        unfinished = agents
        while unfinished:
            answers = await ask_about_repos(self._http, token, unfinished, questions, size=group)
            more: list[AgentRow] = []
            for a in unfinished:
                if a.id not in answers:
                    # Half a count is worse than the last reading.
                    counts.pop(a.id, None)
                    continue
                # A repository that is gone has released nothing.
                found = (answers[a.id]["repo"] or {}).get("releases") or {"nodes": []}
                recent = sum(
                    datetime.fromisoformat(r["createdAt"]) >= cutoff for r in found["nodes"]
                )
                counts[a.id] = counts.get(a.id, 0) + recent
                if (
                    recent
                    and recent == len(found["nodes"])
                    and found["pageInfo"]["hasNextPage"]
                    and counts[a.id] < MOST
                ):
                    read_to[a.github_repo or ""] = found["pageInfo"]["endCursor"]
                    more.append(a)
            unfinished, page, group = more, 100, 10
        now = datetime.now(UTC)
        return [
            SignalReading(
                agent_id=agent_id,
                source=self.source,
                value=float(min(MOST, n)),
                captured_at=now,
            )
            for agent_id, n in counts.items()
        ]
