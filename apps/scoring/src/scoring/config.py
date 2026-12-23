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

    # Foundation models: 5 pillars, capability first. Until December
    # 2026 these were adoption 0.25, quality 0.35, momentum 0.10,
    # community 0.10, efficiency 0.20, and price could cancel most of
    # a frontier model's Quality lead: the board's top 10 was mostly
    # cheap mid-tier models. Community now has real data (LMArena
    # votes, Hugging Face derivatives), so it carries more. Each can
    # be set back with WEIGHT_FM_* in the environment. Sums to 1.0.
    weight_fm_adoption: float = 0.20
    weight_fm_quality: float = 0.45
    weight_fm_momentum: float = 0.10
    weight_fm_community: float = 0.15
    weight_fm_efficiency: float = 0.10

    # Efficiency is value for money: price against the cheapest model
    # of equal-or-better measured Quality (compute.ValueFrontier), not
    # against a fixed $/M anchor. Cost per task (AA) is preferred over
    # per-token price. EFFICIENCY_VALUE_FRONTIER=false restores the
    # fixed anchors, capped at Quality as below.
    efficiency_value_frontier: bool = True
    # "Equal or better" allows this many Quality points of noise, so a
    # model isn't judged against one that is cheaper but scored lower.
    value_quality_tolerance: float = 2.0
    # Efficiency = this share of value + the rest speed (tokens/s).
    efficiency_value_weight: float = 0.7
    # Fixed-anchor mode only: Efficiency can't exceed Quality
    # (compute.cap_efficiency). False there is price and speed alone.
    efficiency_capped_by_quality: bool = True
    # Below three benchmarks, missing ones count as the 50th percentile
    # (compute.benchmark_quality). QUALITY_PARTIAL_COVERAGE=false leaves
    # those models Unrated on Quality, the rule before December 2026.
    quality_partial_coverage: bool = True

    # An unmeasured pillar counts at this share of the kind's median for
    # that pillar (0 = counts as zero, the rule before December 2026).
    missing_pillar_factor: float = 0.75
    # The same, for closed-source agents, whose code can't be read.
    closed_source_missing_factor: float = 1.0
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
