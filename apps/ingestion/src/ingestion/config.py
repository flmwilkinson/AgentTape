from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(
        default="postgresql+asyncpg://agenttape:agenttape@localhost:5432/agenttape"
    )
    redis_url: str = Field(default="redis://localhost:6379/0")

    # Optional auth — sources soft-fail without these.
    github_token: str | None = None
    huggingface_token: str | None = None
    reddit_client_id: str | None = None
    reddit_client_secret: str | None = None
    # Semantic Scholar gates personal email; OpenAlex is the equivalent
    # open replacement and only wants a contact mailto. Either or both
    # may be set — the citation ingestor prefers OpenAlex when present.
    semantic_scholar_api_key: str | None = None
    openalex_mailto: str | None = None
    # Stack Overflow public read works without auth at low rate. A
    # free key lifts the daily quota from 300 → 10,000.
    stackexchange_key: str | None = None
    # Product Hunt: optional. If unset the ingestor soft-skips. Token
    # comes from a free OAuth app at api.producthunt.com.
    product_hunt_token: str | None = None
    # Bluesky: optional. The public search API recently went auth-only.
    # Use your account handle (e.g. "you.bsky.social") and an app
    # password from https://bsky.app/settings/app-passwords (NOT your
    # main login password). Soft-skips if either is missing.
    bluesky_handle: str | None = None
    bluesky_app_password: str | None = None
    # Artificial Analysis: free API at artificialanalysis.ai. Drives
    # the FM Efficiency pillar (price + speed) and supplements
    # benchmark coverage on the newest flagships that scraping
    # misses (Opus 4.7, GPT-5.5, Gemini 3.1 Pro, etc.). Soft-skips
    # the ingestor if absent. 1000 requests/day free tier is
    # comfortable for our slow tier.
    artificial_analysis_api_key: str | None = None
    # Any OpenRouter API key; reading the usage datasets costs nothing.
    openrouter_api_key: str | None = None

    # How often each tier collects (seconds). See ingestion.tiers.
    fast_tier_seconds: int = 15 * 60
    mentions_tier_seconds: int = 30 * 60
    medium_tier_seconds: int = 60 * 60
    slow_tier_seconds: int = 24 * 60 * 60

    # How often the database is updated, and with it the site. Every
    # update keeps Neon awake for its own length plus five minutes, so
    # these numbers set the bill: see "Updates and cost" in
    # infra/cloud/README.md. Hours are UTC.
    update_minutes_day: int = 15
    update_minutes_night: int = 60
    update_day_start_hour: int = 7
    update_day_end_hour: int = 23
    # Charts keep about one reading an hour however often we collect.
    history_gap_minutes: int = 55

    # Updates slow down when the month is spending faster than this.
    # ingestion.update estimates the spend from how long the database has
    # been awake. Neon's own spending limit is the backstop.
    neon_monthly_budget_usd: float = 6.0
    neon_usd_per_cu_hour: float = 0.106
    neon_compute_units: float = 0.25

    # Spike threshold — emit signal_spike when new value is > this multiple of prior.
    spike_multiplier: float = 2.0

    # Manipulation thresholds.
    star_spike_24h_multiplier: float = 10.0
    min_contributors_for_organic_spike: int = 5
    # A flag that stops re-firing expires this many days after it was
    # last raised. Mirrored in scoring.config so the scorer never
    # excludes a signal on a flag ingestion has already let lapse.
    manipulation_flag_ttl_days: int = 14

    user_agent: str = "AgentTape-Ingestion/0.0 (+https://github.com/flmwilkinson/AgentTape)"


def get_settings() -> Settings:
    return Settings()
