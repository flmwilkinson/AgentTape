"""Tier registry: how often each source is collected.

Collecting doesn't touch the database (``ingestion.buffer``), so these
intervals are set by what each source allows, not by what storing costs.
How often the site changes is ``Settings.update_minutes_day``.

    fast      15 min   a handful of requests covers every agent
    mentions  30 min   one search per agent, near the source's hourly limit
    medium    hourly   one or more requests per agent
    slow      daily    sources that publish daily or are slow to read
"""
from __future__ import annotations

from typing import ClassVar

from ingestion.sources import (
    ArtificialAnalysisIngestor,
    ArxivCitationsIngestor,
    ArxivIngestor,
    BenchmarksIngestor,
    BlueskyMentions7dIngestor,
    CratesDownloads90dIngestor,
    DiscordMembersIngestor,
    DockerHubPulls30dIngestor,
    FMLeaderboardsIngestor,
    GithubCommits7dIngestor,
    GithubContributorsIngestor,
    GithubFirstResponseHours30dIngestor,
    GithubForksIngestor,
    GithubIssueCloseRate30dIngestor,
    GithubMentions7dIngestor,
    GithubReleases90dIngestor,
    GithubReposUsingModelIngestor,
    GithubStarsIngestor,
    GoogleTrendsScoreIngestor,
    HFDownloads30dIngestor,
    HFLikesIngestor,
    HFModelHubIngestor,
    HFTrendingRankIngestor,
    HNMentions7dIngestor,
    Ingestor,
    LMArenaVotesIngestor,
    MCPRegistryListedIngestor,
    NewsMentionsIngestor,
    NPMWeeklyIngestor,
    OpenRouterAppTokens30dIngestor,
    OpenRouterPricingIngestor,
    OpenRouterTokenVolume30dIngestor,
    ProductHuntUpvotesIngestor,
    PyPIMonthlyIngestor,
    RedditMentions7dIngestor,
    RedditPoints7dIngestor,
    StackOverflowQuestions7dIngestor,
    WikipediaViews30dIngestor,
)

FAST: list[type[Ingestor]] = [
    GithubStarsIngestor,
    GithubForksIngestor,
    HFTrendingRankIngestor,
    # Blended $/M price for every OpenRouter model, the Efficiency
    # pillar's cost input. One public request.
    OpenRouterPricingIngestor,
]

# Algolia allows 10,000 requests an hour from one address and this makes
# one per agent, so 30 minutes is the floor up to 5,000 agents.
MENTIONS: list[type[Ingestor]] = [HNMentions7dIngestor]

MEDIUM: list[type[Ingestor]] = [
    BlueskyMentions7dIngestor,
    GithubContributorsIngestor,
    GithubCommits7dIngestor,
    HFLikesIngestor,
    HFDownloads30dIngestor,
    RedditPoints7dIngestor,
    RedditMentions7dIngestor,
    NPMWeeklyIngestor,
    PyPIMonthlyIngestor,
    MCPRegistryListedIngestor,
    StackOverflowQuestions7dIngestor,
    GithubMentions7dIngestor,
    # MastodonMentions7dIngestor is deliberately not scheduled:
    # anonymous /api/v2/search returns an empty statuses list on every
    # instance we query, so it produced zero readings while costing
    # ~5 requests per agent per hour. Re-add once it has an
    # authenticated instance token.
    # Migration 0007 — Priority A/B signal ingestors at the medium
    # cadence. They're either GitHub-token-rate-bounded (releases,
    # close-rate) or external API soft-rate (Docker, Crates, Discord).
    DockerHubPulls30dIngestor,
    CratesDownloads90dIngestor,
    GithubReleases90dIngestor,
    GithubIssueCloseRate30dIngestor,
    DiscordMembersIngestor,
]

SLOW: list[type[Ingestor]] = [
    BenchmarksIngestor,
    ArxivCitationsIngestor,
    ArxivIngestor,
    ProductHuntUpvotesIngestor,
    FMLeaderboardsIngestor,
    # Foundation-model Community: LMArena vote counts (every model)
    # and Hugging Face likes / downloads / derivative models (open
    # weights, repo found through OpenRouter's hugging_face_id).
    LMArenaVotesIngestor,
    HFModelHubIngestor,
    # Artificial Analysis API — canonical FM source. Writes
    # benchmark_results for ~15 canonical benchmarks (Intelligence
    # Index components + key individual evals) AND the two new
    # Efficiency signals (price + speed). Slow tier because the
    # underlying scores update at most daily on AA's side.
    ArtificialAnalysisIngestor,
    # Wikipedia + Google Trends at slow tier — they don't move fast
    # enough to justify hourly polling, and Trends has its own
    # internal once-a-week gate.
    WikipediaViews30dIngestor,
    GoogleTrendsScoreIngestor,
    # First-response-hours is per-issue API-heavy (one comments fetch
    # per recent issue, capped at 30 issues × ~500 repos). Daily is
    # plenty given the underlying medians don't move that fast.
    GithubFirstResponseHours30dIngestor,
    # Cumulative count of GitHub repos referencing each FM. Slow
    # tier — the underlying number doesn't churn faster than daily,
    # and the GitHub Code Search API is the slowest of our github
    # endpoints (30 req/min authenticated).
    GithubReposUsingModelIngestor,
    # OpenRouter's usage datasets update once a day.
    OpenRouterTokenVolume30dIngestor,
    OpenRouterAppTokens30dIngestor,
    # News mentions across a curated set of tech-news RSS feeds.
    # Slow because the feeds only refresh ~daily and the signal
    # ("is this in the news") doesn't move minute-to-minute.
    NewsMentionsIngestor,
]


class TierName:
    FAST: ClassVar[str] = "fast"
    MENTIONS: ClassVar[str] = "mentions"
    MEDIUM: ClassVar[str] = "medium"
    SLOW: ClassVar[str] = "slow"


TIERS: dict[str, list[type[Ingestor]]] = {
    TierName.FAST: FAST,
    TierName.MENTIONS: MENTIONS,
    TierName.MEDIUM: MEDIUM,
    TierName.SLOW: SLOW,
}

INGESTOR_BY_NAME: dict[str, type[Ingestor]] = {
    cls.name: cls for tier in TIERS.values() for cls in tier
}
