"""Tier registry — which ingestor classes belong to which tier.

The tier intervals come from settings so tests can crank them down.
Spec'd cadences:

    fast    every 5–15 min
    medium  every 1–6 hours
    slow    daily

We pick fast=5min, medium=60min, slow=24h as the sane defaults.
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
    HNMentions7dIngestor,
    HFTrendingRankIngestor,
    BlueskyMentions7dIngestor,
]

MEDIUM: list[type[Ingestor]] = [
    GithubForksIngestor,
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
    # Blended $/M price for every OpenRouter model — the Efficiency
    # pillar's cost input. One public request per tick.
    OpenRouterPricingIngestor,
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
    # OpenRouter token volume is read off each model's public page
    # (1–2 MB each, ~550 models) — daily is the right cadence for
    # that much HTML, and the chart it carries is daily anyway.
    OpenRouterTokenVolume30dIngestor,
    # News mentions across a curated set of tech-news RSS feeds.
    # Slow because the feeds only refresh ~daily and the signal
    # ("is this in the news") doesn't move minute-to-minute.
    NewsMentionsIngestor,
]


class TierName:
    FAST: ClassVar[str] = "fast"
    MEDIUM: ClassVar[str] = "medium"
    SLOW: ClassVar[str] = "slow"


TIERS: dict[str, list[type[Ingestor]]] = {
    TierName.FAST: FAST,
    TierName.MEDIUM: MEDIUM,
    TierName.SLOW: SLOW,
}

INGESTOR_BY_NAME: dict[str, type[Ingestor]] = {
    cls.name: cls for tier in TIERS.values() for cls in tier
}
