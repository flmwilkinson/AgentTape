from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(
        default="postgresql+asyncpg://agenttape:agenttape@localhost:5432/agenttape"
    )
    redis_url: str = Field(default="redis://localhost:6379/0")

    # Optional Claude for rebalance narratives.
    anthropic_api_key: str | None = None

    # Manipulation flags older than this no longer exclude signals.
    # Same value as ingestion.config; ingestion also drops them from
    # the agent row, this is the scorer's own check against stale rows.
    manipulation_flag_ttl_days: int = 14

    # Debounce — each agent recomputes at most once every N seconds even if
    # 50 signals change in that window.
    recompute_debounce_seconds: int = 60

    # Index snapshot + heartbeat cadence. 1 hour to match the
    # ingestion fast/medium tiers (which moved from 5 min to 1 hour
    # in commit 84d269a to bound Neon storage growth). Originally
    # aligned at 5 min — when ingestion slowed but heartbeat
    # didn't, the scoring loop recomputed every admitted agent 12
    # times an hour to fold in data that was only updating once
    # an hour. Plus the per-agent benchmark percentile query
    # ran ~820 times per heartbeat, which burned the Neon free-tier
    # compute budget (96 / 100 CU-hours in 22 days). Both fixed:
    # heartbeat slowed here, query batched in compute.py.
    snapshot_interval_seconds: int = 60 * 60
    heartbeat_recompute_seconds: int = 60 * 60

    # Pillar weights are entity-kind specific. Applications and
    # foundation models have different "what makes them good" profiles:
    #
    #   • Apps win on real-world adoption + community investment
    #     (npm/PyPI installs, contributors, forks, MCP listings).
    #     Benchmarks rarely apply, momentum is hype-prone.
    #   • Foundation models win on benchmarks (Quality) and how widely
    #     they power other tools (Adoption, including
    #     github_repos_using_model). Community is real but secondary.
    #
    # Both sets sum to 1.0 so headline scores stay on the 0-100 scale.
    # Keeping a single set used to penalise mature apps that don't have
    # benchmark coverage and reward newer projects with momentum noise.
    weight_app_adoption: float = 0.40
    weight_app_quality: float = 0.20
    weight_app_momentum: float = 0.10
    weight_app_community: float = 0.30

    # Foundation models: 5 pillars. Efficiency (cost+speed via
    # Artificial Analysis) gets real weight because production
    # buyers genuinely care — a slow+expensive flagship loses real
    # ground to a fast+cheap mid-tier model. Sums to 1.0.
    weight_fm_adoption: float = 0.25
    weight_fm_quality: float = 0.35
    weight_fm_momentum: float = 0.10
    weight_fm_community: float = 0.10
    weight_fm_efficiency: float = 0.20

    # An unmeasured pillar counts at this share of the kind's median for
    # that pillar (0 = counts as zero, the rule before December 2026).
    missing_pillar_factor: float = 0.75
    # How long recompute batches reuse the pillar medians. Matches the
    # heartbeat so the debouncer's small batches don't re-query.
    population_stats_ttl_seconds: int = 60 * 60

    # Legacy single-set weights — kept as a fallback for any callers
    # that still want a single number (eg. unit tests). Prefer the
    # entity-kind specific fields above.
    weight_adoption: float = 0.35
    weight_quality: float = 0.30
    weight_momentum: float = 0.20
    weight_community: float = 0.15

    user_agent: str = "AgentTape-Scoring/0.0"


def get_settings() -> Settings:
    return Settings()
