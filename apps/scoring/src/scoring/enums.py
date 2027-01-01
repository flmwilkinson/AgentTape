"""Mirror of the Postgres ENUMs in apps/api migration 0001."""
from __future__ import annotations

import enum


class SignalSource(str, enum.Enum):
    GITHUB_STARS = "github_stars"
    GITHUB_FORKS = "github_forks"
    GITHUB_COMMITS_7D = "github_commits_7d"
    GITHUB_CONTRIBUTORS = "github_contributors"
    HF_DOWNLOADS_30D = "hf_downloads_30d"
    HF_LIKES = "hf_likes"
    HF_TRENDING_RANK = "hf_trending_rank"
    NPM_WEEKLY = "npm_weekly"
    PYPI_MONTHLY = "pypi_monthly"
    MCP_REGISTRY_LISTED = "mcp_registry_listed"
    HN_POINTS_7D = "hn_points_7d"
    HN_MENTIONS_7D = "hn_mentions_7d"
    REDDIT_POINTS_7D = "reddit_points_7d"
    REDDIT_MENTIONS_7D = "reddit_mentions_7d"
    BENCHMARK_SCORE = "benchmark_score"
    ARXIV_CITATIONS = "arxiv_citations"
    BLUESKY_MENTIONS_7D = "bluesky_mentions_7d"
    STACKOVERFLOW_QUESTIONS_7D = "stackoverflow_questions_7d"
    PRODUCTHUNT_UPVOTES = "producthunt_upvotes"
    GITHUB_MENTIONS_7D = "github_mentions_7d"
    # Migration 0007.
    DOCKER_PULLS_30D = "docker_pulls_30d"
    CRATES_DOWNLOADS_90D = "crates_downloads_90d"
    GITHUB_RELEASES_90D = "github_releases_90d"
    GITHUB_ISSUE_CLOSE_RATE_30D = "github_issue_close_rate_30d"
    WIKIPEDIA_VIEWS_30D = "wikipedia_views_30d"
    DISCORD_MEMBERS = "discord_members"
    GOOGLE_TRENDS_SCORE = "google_trends_score"
    # Migration 0008.
    OPENROUTER_TOKEN_VOLUME_30D = "openrouter_token_volume_30d"
    GITHUB_FIRST_RESPONSE_HOURS_30D = "github_first_response_hours_30d"
    # Migration 0009.
    GITHUB_REPOS_USING_MODEL = "github_repos_using_model"
    # Migration 0010. Mentions across mainstream tech press
    # (GDELT primary, RSS fallback). Drives Adoption for both kinds.
    NEWS_MENTIONS_30D = "news_mentions_30d"
    # Migration 0011. Mastodon public-search hit count.
    MASTODON_MENTIONS_7D = "mastodon_mentions_7d"
    # Migration 0012. FM Efficiency pillar — Cost + Speed.
    OPENROUTER_PRICE_BLENDED = "openrouter_price_blended"
    OUTPUT_TOKENS_PER_SECOND = "output_tokens_per_second"
    # Migration 0014. Foundation-model Community pillar.
    LMARENA_VOTES = "lmarena_votes"
    HF_DERIVATIVE_MODELS = "hf_derivative_models"
    # Migration 0015 — USD to run one Artificial Analysis Intelligence
    # Index task, reasoning tokens included (cost per task, not per token).
    AA_COST_PER_TASK = "aa_cost_per_task"
    # Migration 0016. Tokens an agent sent through OpenRouter in 30 days.
    OPENROUTER_APP_TOKENS_30D = "openrouter_app_tokens_30d"


class EventKind(str, enum.Enum):
    AGENT_ADMITTED = "agent_admitted"
    SCORE_CHANGED = "score_changed"
    RANK_CHANGED = "rank_changed"
    INDEX_REBALANCED = "index_rebalanced"
    SIGNAL_SPIKE = "signal_spike"
    AGENT_FLAGGED = "agent_flagged"


# Pillar -> signal sources mapping. Signals get added here so they
# actually contribute to the per-pillar score; if you add an
# ingestor without adding the source to the right pillar, the data
# accumulates in the signals table but never moves the score.
ADOPTION_SOURCES: list[SignalSource] = [
    SignalSource.GITHUB_STARS,
    SignalSource.HF_DOWNLOADS_30D,
    SignalSource.NPM_WEEKLY,
    SignalSource.PYPI_MONTHLY,
    SignalSource.MCP_REGISTRY_LISTED,
    SignalSource.STACKOVERFLOW_QUESTIONS_7D,
    SignalSource.PRODUCTHUNT_UPVOTES,
]

COMMUNITY_SOURCES: list[SignalSource] = [
    SignalSource.GITHUB_CONTRIBUTORS,
    SignalSource.HN_POINTS_7D,
    SignalSource.REDDIT_POINTS_7D,
    SignalSource.BLUESKY_MENTIONS_7D,
]

# For Momentum's rate-of-change.
MOMENTUM_SOURCES: list[SignalSource] = ADOPTION_SOURCES
