"""Unified score computation.

One formula for both application agents and foundation models. No
metadata-derived inflation. Every point of every pillar maps to a
specific signal reading the agent has on file.

The maths
---------

For any count-shaped signal S with raw value v and an absolute
"value-where-it-scores-50" anchor:

    scaled(v, anchor) = min(100, 50 * log10(v + 1) / log10(anchor + 1))

That gives a stable 0–100 score per signal that doesn't depend on
the population of other agents. A model with 100k HF downloads
scores 50 forever, regardless of who else is in the dataset.

Pillar score = arithmetic mean of available scaled signals bound to
that pillar, except Adoption, which is a weighted mean of signal
groups (see ADOPTION_GROUPS). If no signals are present for a pillar,
the pillar is **null** (Unrated).

The headline AgentScore is the weighted sum of the pillars. A pillar
with no data counts at MISSING_PILLAR_FACTOR times the median of that
pillar for the agent's kind, so an unmeasured pillar neither counts as
zero nor as typical. ``coverage`` records the share of the headline
weight that rests on measured pillars. If every pillar is null, the
agent is Unrated as a whole.

Closed-source agents have no repository to read, so for them "no data"
is normal and says nothing about the product: a pillar that can't be
measured counts as exactly typical (CLOSED_SOURCE_MISSING_FACTOR, 1.0).

Pillar source lists and weights differ by entity_kind (see
PILLAR_SOURCES and pillar_weights), so compare scores within a kind.

Efficiency (foundation models) is the exception to absolute anchors.
It is value for money: a model's price against the cheapest model of
equal-or-better measured Quality (``ValueFrontier``), because the price
of a fixed level of capability falls by 10x or more a year and any
fixed $/M anchor goes stale.
"""
from __future__ import annotations

import json
import logging
import math
import time
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from scoring.batch import (
    MOMENTUM_DAYS,
    SCORE_FIELDS,
    ScoringBatch,
    insert_score_events,
    insert_scores,
    is_no_data,
    load_batch,
)
from scoring.breakdown import pillar_breakdown, store_breakdowns
from scoring.config import Settings, get_settings
from scoring.enums import SignalSource

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- types


@dataclass
class PillarScores:
    adoption: float | None
    quality: float | None
    momentum: float | None
    community: float | None
    # Migration 0012. FM-only 5th pillar — cost + speed. Always None
    # for applications (the pillar map's efficiency list is empty so
    # ``_pillar_value`` returns no contributions). Stored in scores
    # alongside the other pillars.
    efficiency: float | None
    manipulation_resistance: float
    agent_score: float | None
    inputs: dict[str, Any] = field(default_factory=dict)
    # Share of the headline weight resting on measured pillars, 0–1.
    # Not stored: the API can derive it from which pillars are null.
    coverage: float | None = None


@dataclass
class PopulationStats:
    """Per-kind pillar medians, used to fill an unmeasured pillar.

    ``pillar_medians[kind][pillar]`` is the median of that pillar among
    admitted agents of the kind that have it rated. ``kind`` is
    ``foundation_model`` or ``application`` (every non-model kind uses
    the application weights). Empty when nothing has been scored yet,
    in which case a missing pillar counts as zero.
    """

    pillar_medians: dict[str, dict[str, float]] = field(default_factory=dict)


# ----------------------------------------------------------- anchor table

# Each anchor is the raw value at which the signal scores exactly 50.
# Lower values curve toward 0; higher values flatten toward 100. These
# numbers are documented on the public methodology page so readers can
# argue with them.
ANCHORS: dict[SignalSource, float] = {
    SignalSource.GITHUB_STARS: 1_000,
    SignalSource.GITHUB_FORKS: 200,
    SignalSource.GITHUB_CONTRIBUTORS: 30,
    SignalSource.GITHUB_COMMITS_7D: 50,
    SignalSource.GITHUB_MENTIONS_7D: 20,
    SignalSource.HF_DOWNLOADS_30D: 100_000,
    SignalSource.HF_LIKES: 200,
    SignalSource.NPM_WEEKLY: 1_000,
    SignalSource.PYPI_MONTHLY: 10_000,
    SignalSource.HN_MENTIONS_7D: 10,
    SignalSource.HN_POINTS_7D: 100,
    SignalSource.REDDIT_MENTIONS_7D: 10,
    SignalSource.REDDIT_POINTS_7D: 100,
    SignalSource.BLUESKY_MENTIONS_7D: 10,
    SignalSource.PRODUCTHUNT_UPVOTES: 100,
    SignalSource.ARXIV_CITATIONS: 100,
    # Migration 0007 — Priority A/B/C signals.
    # Docker pull_count is lifetime cumulative; 100k is the inflection
    # point for "self-hosted agents people are actually deploying".
    SignalSource.DOCKER_PULLS_30D: 100_000,
    SignalSource.CRATES_DOWNLOADS_90D: 10_000,
    # GitHub releases per 90 days. 6 = "one every two weeks" = 50.
    SignalSource.GITHUB_RELEASES_90D: 6,
    # Issue close-rate signal is already pre-multiplied by 100, so
    # 100 == 1:1 close-to-open which deserves the median 50 anchor.
    SignalSource.GITHUB_ISSUE_CLOSE_RATE_30D: 100,
    # Wikipedia 30d sum. 100k = a real public footprint (top FMs).
    SignalSource.WIKIPEDIA_VIEWS_30D: 100_000,
    SignalSource.DISCORD_MEMBERS: 5_000,
    # Google Trends is 0–100 already; treat as already-scaled, anchor
    # at 30 so a sustained mid-interest term (~30) reads as 50.
    SignalSource.GOOGLE_TRENDS_SCORE: 30,
    # Migration 0008.
    # OpenRouter 30-day token volume, read off each model's public
    # page. The distribution spans ~1e6 (nobody) to ~2e13 (the busiest
    # open model): 100M = 50 is "real but niche traffic"; 10T lands in
    # the 80s. The old 1B anchor put 100 at 1e18 tokens and squeezed a
    # 6,000x range (3.5B .. 22T) into 53..74.
    SignalSource.OPENROUTER_TOKEN_VOLUME_30D: 100_000_000,
    # The same traffic, counted per app. Same unit, same anchor.
    SignalSource.OPENROUTER_APP_TOKENS_30D: 100_000_000,
    # github_first_response_hours_30d uses an INVERSE special case in
    # scaled() — anchor here is the value-where-the-score-is-50.
    # 24h ↔ 50 means "a one-day median response is the par baseline".
    SignalSource.GITHUB_FIRST_RESPONSE_HOURS_30D: 24,
    # Repositories naming a foundation model in their name, description
    # or README (GitHub repo search). 1,000 repos = 50 — real ecosystem
    # traction. A new flagship reads ~1,800 (54) a few days in; family
    # base names run to ~160k (87). The old 100 anchor pegged anything
    # over ~10k at 100 and the whole top of the board tied.
    SignalSource.GITHUB_REPOS_USING_MODEL: 1_000,
    # Tech-news mentions in the last 30 days. Producer is GDELT
    # (~150k outlets) with the curated RSS list as a fallback.
    # Anchor at 30 because the GDELT corpus is much wider than the
    # old RSS-only signal — saturating at 250 (the API ceiling)
    # keeps the truly famous flagships pegged near 100, and
    # 30 articles in a month is a fair "household name" threshold.
    SignalSource.NEWS_MENTIONS_30D: 30,
    # Mastodon mentions across a few large instances. Sister of
    # Bluesky — anchor at 5 (lower than Bluesky's 10) because
    # Mastodon's federated public-search returns less than Bluesky's
    # global firehose for the same agent.
    SignalSource.MASTODON_MENTIONS_7D: 5,
    # Migration 0012 — FM Efficiency signals.
    # Blended price per million tokens (7:2:1 cache:input:output since
    # December 2026). Only used with EFFICIENCY_VALUE_FRONTIER=false.
    # Inverse-anchored via the special case in scaled(): cheaper =
    # higher. $1.50/M = score 50 (mid-tier flagships like Claude
    # Sonnet land here on the cache-weighted blend); $0.20/M ≈ 90,
    # $5/M ≈ 0.
    SignalSource.OPENROUTER_PRICE_BLENDED: 1.5,
    # Output tokens per second — higher = better. Anchor at 50
    # tok/s = score 50. A frontier model serving at ~150 tok/s
    # lands ~75; a slow cloud model at 20 tok/s lands ~30.
    SignalSource.OUTPUT_TOKENS_PER_SECOND: 50,
    # Migration 0014 — FM Community signals.
    # LMArena votes, summed over a model's reasoning-effort entries.
    # Live range ~1.8k (just listed) to ~190k (long-standing
    # flagships), median ~30k. 3,000 = 50 is "a few weeks on the
    # arena"; 30k lands ~64, 150k ~74.
    SignalSource.LMARENA_VOTES: 3_000,
    # Fine-tunes + adapters + quantizations + merges on the Hub.
    # Median open model ~100 (= 50); the most built-on (Qwen, Llama
    # bases) run to several thousand (90+).
    SignalSource.HF_DERIVATIVE_MODELS: 100,
}


def scaled(value: float, source: SignalSource) -> float:
    """Map a raw signal value to a 0–100 score via log-anchor curve."""
    if source == SignalSource.BENCHMARK_SCORE:
        # Benchmarks already publish on a 0–100 scale.
        return max(0.0, min(100.0, value))
    if source == SignalSource.MCP_REGISTRY_LISTED:
        # Binary signal: listed (1) → 75, not listed (0) → 0.
        return 75.0 if value > 0 else 0.0
    if source == SignalSource.HF_TRENDING_RANK:
        # Inverted: rank 1 = best, anchor at rank 10 = 50. Use the
        # same log curve but on the inverse scale.
        if value <= 0:
            return 50.0
        # rank 1 → ~85, rank 10 → 50, rank 100 → ~0
        return max(0.0, min(100.0, 100.0 - 50.0 * math.log10(value) / math.log10(10)))
    if source == SignalSource.GITHUB_FIRST_RESPONSE_HOURS_30D:
        # Inverted: 0h ≈ 100 (instant), anchor 24h = 50, > 7d ≈ 0.
        # Same log curve, mirrored — same maths as HF trending rank.
        anchor = ANCHORS.get(source, 24.0)
        if value <= 0:
            return 100.0
        return max(
            0.0,
            min(100.0, 100.0 - 50.0 * math.log10(value + 1) / math.log10(anchor + 1)),
        )
    if source == SignalSource.OPENROUTER_PRICE_BLENDED:
        # Inverted: cheaper = higher. $0/M ≈ 100, $1.50/M = 50.
        # Same mirrored log curve as github_first_response_hours.
        anchor = ANCHORS.get(source, 1.5)
        if value <= 0:
            return 100.0
        return max(
            0.0,
            min(100.0, 100.0 - 50.0 * math.log10(value + 1) / math.log10(anchor + 1)),
        )
    log_anchor = ANCHORS.get(source)
    if log_anchor is None:
        # Unknown signal — neutral score. Shouldn't happen if enums match.
        return 50.0
    if value < 0:
        value = 0.0
    return min(100.0, 50.0 * math.log10(value + 1) / math.log10(log_anchor + 1))


def scaled_roc(now: float, then: float) -> float:
    """Map a 7-day rate-of-change to a 0–100 score.

    +0% growth = 50, +100% = 100, -50% = 0, capped at extremes.
    Guards against then=0 with a max() floor so brand-new signals
    don't blow up the formula.
    """
    base = max(then, 1.0)
    roc = (now - then) / base
    return max(0.0, min(100.0, 50.0 + 50.0 * roc))


# ---------------------------------------------------------- adoption groups


@dataclass(frozen=True)
class SignalGroup:
    """Related signals scored as one input to a pillar.

    ``combine`` is ``"mean"`` (average of the signals with a reading) or
    ``"best"`` (the highest-scoring signal plus BREADTH_BONUS of each
    other one, capped at 100). ``best`` is for channels that measure the
    same thing in different places, such as installs from PyPI and npm:
    a second, smaller channel adds a little and can never lower the
    group.

    A ``lift_only`` group counts only when it scores above the mean of
    the other groups, so it can raise the pillar and never lower it. It
    is for partial views of use, where a low reading means "goes
    elsewhere" as often as "little used".
    """

    name: str
    weight: float
    sources: tuple[SignalSource, ...]
    combine: str = "mean"
    lift_only: bool = False


BREADTH_BONUS = 0.1
"""Share of each non-leading channel's score added in a ``best`` group."""

# Adoption answers "how many people use this?". The groups are weighted
# by how directly they measure use; a group with no readings drops out
# and the rest are renormalised. Before December 2026 Adoption was the
# plain mean of every signal with a reading, so an app with 5,000 stars
# lost 16 points by also publishing a small PyPI package, and four
# chatter signals outvoted token volume for foundation models.
ADOPTION_GROUPS_APPLICATION: tuple[SignalGroup, ...] = (
    SignalGroup(
        "installs",
        0.45,
        (
            SignalSource.PYPI_MONTHLY,
            SignalSource.NPM_WEEKLY,
            SignalSource.CRATES_DOWNLOADS_90D,
            SignalSource.DOCKER_PULLS_30D,
            SignalSource.HF_DOWNLOADS_30D,
        ),
        combine="best",
    ),
    SignalGroup("stars", 0.20, (SignalSource.GITHUB_STARS,)),
    SignalGroup(
        "talk",
        0.25,
        (
            SignalSource.GITHUB_MENTIONS_7D,
            SignalSource.NEWS_MENTIONS_30D,
            SignalSource.PRODUCTHUNT_UPVOTES,
        ),
    ),
    # Listed → 75. Not listed counts as no data (most applications are
    # not MCP servers; a zero here used to halve their Adoption).
    SignalGroup("listings", 0.10, (SignalSource.MCP_REGISTRY_LISTED,)),
    # Tokens sent through OpenRouter. On top of the 1.0 above, because it
    # only counts when it helps: an agent that calls OpenAI or Anthropic
    # directly shows little traffic here however widely it is used.
    SignalGroup(
        "traffic", 0.30, (SignalSource.OPENROUTER_APP_TOKENS_30D,), lift_only=True
    ),
)

ADOPTION_GROUPS_FOUNDATION_MODEL: tuple[SignalGroup, ...] = (
    # Production traffic: the most direct public measure of use.
    # lift_only: the feed covers each day's 50 busiest models, so the one
    # in 45th place must not score below the one in 55th with no reading.
    SignalGroup(
        "tokens", 0.40, (SignalSource.OPENROUTER_TOKEN_VOLUME_30D,), lift_only=True
    ),
    # Repositories naming the model: developers building on it.
    SignalGroup("repos", 0.25, (SignalSource.GITHUB_REPOS_USING_MODEL,)),
    # Open-weight downloads; closed models have none and the group drops out.
    SignalGroup("downloads", 0.15, (SignalSource.HF_DOWNLOADS_30D,)),
    # Attention rather than use, so one combined share.
    SignalGroup(
        "talk",
        0.20,
        (
            SignalSource.HN_MENTIONS_7D,
            SignalSource.BLUESKY_MENTIONS_7D,
            SignalSource.GITHUB_MENTIONS_7D,
            SignalSource.NEWS_MENTIONS_30D,
            SignalSource.GITHUB_STARS,
        ),
    ),
)


# Community answers "how many people care about this model?". Until
# December 2026 it read GitHub contributors and Hugging Face likes,
# neither of which any foundation model had, so it was Unrated for
# all of them. Two groups now: people who have tried it head to head
# (LMArena votes, closed models included) and people who build on the
# open weights (derivative models and likes on its Hub repo). A
# closed model has no Hub repo; that group drops out and the votes
# group carries the pillar.
COMMUNITY_GROUPS_FOUNDATION_MODEL: tuple[SignalGroup, ...] = (
    SignalGroup("voters", 0.5, (SignalSource.LMARENA_VOTES,)),
    SignalGroup(
        "builders",
        0.5,
        (
            SignalSource.HF_DERIVATIVE_MODELS,
            SignalSource.HF_LIKES,
            SignalSource.GITHUB_CONTRIBUTORS,
        ),
    ),
)


def _group_sources(groups: Sequence[SignalGroup]) -> list[SignalSource]:
    return [src for g in groups for src in g.sources]


def combine_groups(
    scaled_by_source: dict[SignalSource, float],
    groups: Sequence[SignalGroup],
) -> tuple[float | None, dict[str, Any]]:
    """Weighted mean of group scores over the groups that have data.

    ``scaled_by_source`` holds the 0–100 score of every signal with a
    usable reading. Returns (pillar score or None, per-group summary).
    """
    total = 0.0
    total_weight = 0.0
    summary: dict[str, Any] = {}
    # lift_only groups last: each is compared with the mean of the rest.
    for g in sorted(groups, key=lambda g: g.lift_only):
        values = [scaled_by_source[s] for s in g.sources if s in scaled_by_source]
        if not values:
            summary[g.name] = {"weight": g.weight, "status": "no_data"}
            if g.lift_only:
                summary[g.name]["lift_only"] = True
            continue
        if g.combine == "best":
            values.sort(reverse=True)
            score = min(100.0, values[0] + BREADTH_BONUS * sum(values[1:]))
        else:
            score = sum(values) / len(values)
        if g.lift_only and total_weight > 0 and score <= total / total_weight:
            summary[g.name] = {
                "weight": g.weight, "score": score, "status": "not_counted",
            }
            continue
        summary[g.name] = {"weight": g.weight, "score": score}
        total += g.weight * score
        total_weight += g.weight
    if total_weight <= 0:
        return None, summary
    return total / total_weight, summary


# ----------------------------------------------------------- pillar maps

# Sources that are not collected today are deliberately absent from
# every list below, even though the ingestors and anchors exist. A
# listed-but-never-read source changes no score (a missing reading
# contributes nothing) but the methodology page renders these lists as
# "the signals that drive it", and agent pages promised each one on
# "the next tick". Re-add when the input exists:
#   REDDIT_MENTIONS_7D / REDDIT_POINTS_7D — need REDDIT_CLIENT_ID/SECRET.
#   MASTODON_MENTIONS_7D — anonymous instance search returns nothing;
#     needs an instance token, and re-scheduling in ingestion.tiers.
#   WIKIPEDIA_VIEWS_30D — no scout sets facts["wikipedia_title"].
#   ARXIV_CITATIONS for foundation models — no FM has arxiv_ids
#     (applications keep it; the arXiv scout sets theirs).
# STACKOVERFLOW_QUESTIONS_7D was dropped in January 2027 and its collector
# removed. It looked for a tag named after the project, and Stack Overflow
# answers 0 for a tag that doesn't exist, so 282 of the 286 readings in the
# top 300 were zeros, and a zero made up about a quarter of Adoption.

PILLAR_SOURCES_APPLICATION: dict[str, list[SignalSource]] = {
    # Scored by group, see ADOPTION_GROUPS_APPLICATION.
    "adoption": _group_sources(ADOPTION_GROUPS_APPLICATION),
    "quality": [
        SignalSource.BENCHMARK_SCORE,
        SignalSource.GITHUB_FIRST_RESPONSE_HOURS_30D,
        SignalSource.GITHUB_ISSUE_CLOSE_RATE_30D,
    ],
    "momentum": [
        # arXiv citation velocity — research papers citing the tool
        # over time. Useful for academic-adjacent apps (research
        # frameworks, evaluation toolkits) that don't move much on
        # HN/Reddit but get picked up in literature. Same Momentum
        # placement as FMs use, kept consistent in this pass.
        SignalSource.ARXIV_CITATIONS,
        SignalSource.BLUESKY_MENTIONS_7D,
        SignalSource.GITHUB_RELEASES_90D,
        SignalSource.GITHUB_STARS,
        SignalSource.GOOGLE_TRENDS_SCORE,
        SignalSource.HF_DOWNLOADS_30D,
        SignalSource.HN_MENTIONS_7D,
        SignalSource.NPM_WEEKLY,
        SignalSource.PYPI_MONTHLY,
    ],
    "community": [
        SignalSource.BLUESKY_MENTIONS_7D,
        SignalSource.DISCORD_MEMBERS,
        SignalSource.GITHUB_CONTRIBUTORS,
        SignalSource.GITHUB_FORKS,
        SignalSource.HF_LIKES,
        SignalSource.HN_POINTS_7D,
    ],
    # Applications don't have a meaningful Efficiency signal — they
    # run on the user's hardware and don't carry per-token pricing
    # like hosted FMs do. Empty list keeps the structure parallel
    # so compute_for_agent doesn't need entity-kind branching, and
    # apps stay Unrated on Efficiency rather than fake-zero.
    "efficiency": [],
}

PILLAR_SOURCES_FOUNDATION_MODEL: dict[str, list[SignalSource]] = {
    # Scored by group, see ADOPTION_GROUPS_FOUNDATION_MODEL.
    "adoption": _group_sources(ADOPTION_GROUPS_FOUNDATION_MODEL),
    "quality": [
        # Quality is now BENCHMARK_SCORE only for foundation models.
        # ARXIV_CITATIONS was here previously on the theory that
        # peer-reviewed citations stand in for benchmark coverage on
        # newly-released flagships before leaderboards catch up. In
        # practice it harmed the signal it was meant to help: closed
        # flagships (Claude, GPT) don't have linked arxiv papers,
        # ARXIV_CITATIONS scaled to 0, and the mean dragged
        # benchmark-based Quality down to half. Visible in prod as
        # Claude Opus 4.7 at quality=43.7 despite SWE-bench=87.6 etc.
        # Citations moved to Momentum below — they're an academic-
        # adoption rate signal, not a capability signal.
        SignalSource.BENCHMARK_SCORE,
    ],
    "momentum": [
        SignalSource.BLUESKY_MENTIONS_7D,
        SignalSource.GITHUB_MENTIONS_7D,
        SignalSource.GOOGLE_TRENDS_SCORE,
        SignalSource.HF_DOWNLOADS_30D,
        SignalSource.HN_MENTIONS_7D,
        # No token volume here: OpenRouter's feed lists each day's 50
        # busiest models, so one drifting across 50th place would read
        # as growth or collapse.
    ],
    # Scored by group, see COMMUNITY_GROUPS_FOUNDATION_MODEL. The
    # social-mention signals feed Adoption and Momentum and stay out
    # of here, so each signal lives in one pillar.
    "community": _group_sources(COMMUNITY_GROUPS_FOUNDATION_MODEL),
    "efficiency": [
        # FM-only fifth pillar. With EFFICIENCY_VALUE_FRONTIER (the
        # default) it is scored by _efficiency_value instead: price
        # (cost per task, else per-token) against the cheapest model
        # of equal-or-better Quality, plus speed. This list is the
        # fixed-anchor fallback: price through the inverse log anchor
        # in scaled() (cheaper = higher), tokens/sec through the
        # standard curve (faster = higher).
        SignalSource.OPENROUTER_PRICE_BLENDED,
        SignalSource.OUTPUT_TOKENS_PER_SECOND,
    ],
}


def _pillar_sources(entity_kind: str) -> dict[str, list[SignalSource]]:
    if entity_kind == "foundation_model":
        return PILLAR_SOURCES_FOUNDATION_MODEL
    return PILLAR_SOURCES_APPLICATION


def _adoption_groups(entity_kind: str) -> tuple[SignalGroup, ...]:
    if entity_kind == "foundation_model":
        return ADOPTION_GROUPS_FOUNDATION_MODEL
    return ADOPTION_GROUPS_APPLICATION


def _community_groups(entity_kind: str) -> tuple[SignalGroup, ...] | None:
    """Foundation-model Community is grouped; applications keep the plain mean."""
    if entity_kind == "foundation_model":
        return COMMUNITY_GROUPS_FOUNDATION_MODEL
    return None


def _weight_kind(entity_kind: str) -> str:
    """Frameworks and MCP servers are scored with the application weights."""
    return "foundation_model" if entity_kind == "foundation_model" else "application"


# ----------------------------------------------------------- DB queries


MAX_READING_AGE_DAYS: dict[SignalSource, int] = {
    SignalSource.OPENROUTER_TOKEN_VOLUME_30D: 14,
    SignalSource.OPENROUTER_APP_TOKENS_30D: 14,
}
"""Sources whose last reading expires.

Most signals keep their last reading for ever: ingestion only writes a
value when it changes, so an old one can still be current. OpenRouter's
feed lists only the busiest models and apps. One that drops off it stops
getting readings, and its last busy month must not count for ever.
"""


async def _latest_value(
    session: AsyncSession,
    agent_id: UUID,
    source: SignalSource,
    batch: ScoringBatch | None = None,
) -> float | None:
    if batch is not None:
        return batch.latest.get((agent_id, source.value))
    r = await session.execute(
        text(
            """
            SELECT value, captured_at FROM signals
            WHERE agent_id = :aid AND source = CAST(:src AS signal_source)
            ORDER BY captured_at DESC LIMIT 1
            """
        ),
        {"aid": agent_id, "src": source.value},
    )
    row = r.first()
    if row is None or is_no_data(row[0]):
        return None
    max_age = MAX_READING_AGE_DAYS.get(source)
    if max_age is not None and row[1] < datetime.now(UTC) - timedelta(days=max_age):
        return None
    return float(row[0])


async def _value_at(
    session: AsyncSession,
    agent_id: UUID,
    source: SignalSource,
    *,
    days_ago: int,
    batch: ScoringBatch | None = None,
) -> float | None:
    if batch is not None and days_ago == MOMENTUM_DAYS:
        return batch.week_ago.get((agent_id, source.value))
    cutoff = datetime.now(UTC) - timedelta(days=days_ago)
    r = await session.execute(
        text(
            """
            SELECT value FROM signals
            WHERE agent_id = :aid
              AND source = CAST(:src AS signal_source)
              AND captured_at <= :cutoff
            ORDER BY captured_at DESC LIMIT 1
            """
        ),
        {"aid": agent_id, "src": source.value, "cutoff": cutoff},
    )
    row = r.first()
    return float(row[0]) if row and not is_no_data(row[0]) else None


MIN_BENCHMARK_COVERAGE = 3
"""How many distinct benchmarks must an agent appear on before we
assign a Quality score from them.

Below this floor the agent stays Unrated on Quality (rather than
getting a misleading score from a single source). Verified in prod:
``google-gemini-3-flash-preview`` had Quality=98.1 from one lmarena
Elo row, which falsely placed it above Claude Opus 4.7 and GPT-5.5
on the headline ranking. The floor of 3 forces a minimum of three
canonical benchmarks (lmarena, swe-bench-verified, mmlu-pro is a
typical cohort that most frontier models clear) before Quality is
trusted as a comparable signal."""


PARTIAL_BENCHMARK_PRIOR = 50.0
"""Percentile a missing benchmark counts as, below the coverage floor.

Until December 2026 a model on one or two benchmarks was Unrated on
Quality, and with Quality the biggest pillar that sank the newest
flagships: a model at the top of LMArena with nothing else published
yet ranked below hundreds of older models. Now each benchmark short of
the floor counts as the 50th percentile, the population average, so
one top-of-the-board result gives (100 + 50 + 50) / 3 = 67: credit
for the result, well short of a model proven on three or more. The
case the floor was added for (Gemini 3 Flash Preview at 98.1 from one
LMArena row, above Claude Opus 4.7) would read 65."""


COMPOSITE_BENCHMARK = "aa-intelligence-index"
"""Artificial Analysis's index of many separate tests, all run by them.

It meets the coverage floor on its own. Since late October 2026 it is
the only result AA gives free users for a new model, so counting it as
one test of three capped every new flagship: Claude Opus 5.6, top of the
index, read Quality 67 and ranked #78. Checked on the 108 models with
five or more results, scoring each as if only its index and LMArena
results existed: the old rule marked strong models down by 14 points on
average, this one by 2."""


def benchmark_quality(
    n: int | None, mean_pct: float | None, partial: bool = True
) -> float | None:
    """Quality from benchmark coverage ``n`` and mean percentile.

    At or above ``MIN_BENCHMARK_COVERAGE`` it is the mean percentile.
    Below it, the missing benchmarks count at ``PARTIAL_BENCHMARK_PRIOR``
    (or the agent is Unrated with ``partial=False``, the old rule).
    """
    if not n or mean_pct is None:
        return None
    if n >= MIN_BENCHMARK_COVERAGE:
        return float(mean_pct)
    if not partial:
        return None
    missing = MIN_BENCHMARK_COVERAGE - n
    return (n * float(mean_pct) + missing * PARTIAL_BENCHMARK_PRIOR) / MIN_BENCHMARK_COVERAGE


async def _all_agent_benchmark_percentiles(
    session: AsyncSession,
    partial: bool = True,
    coverage: dict[UUID, int] | None = None,
) -> dict[UUID, float | None]:
    """Mean benchmark percentile rank for every agent in ONE query.

    Called at the top of ``recompute_agents`` and passed down to the
    per-agent compute as a dict lookup. Goes from N expensive window-
    function queries per batch to one.

    Burned the Neon free-tier compute budget (96 / 100 CU-hours in 22
    days) before this batching landed: the prior per-agent call ran
    ``PERCENT_RANK() OVER (PARTITION BY benchmark_id ORDER BY score)``
    scanning the full ``benchmark_results`` table on every invocation,
    multiplied by ~820 agents × 288 heartbeats/day. Batched, it's
    one window-function pass per heartbeat regardless of population.

    Returns a map ``agent_id → quality_or_None`` via
    ``benchmark_quality``: agents below ``MIN_BENCHMARK_COVERAGE`` are
    filled toward the 50th percentile (``partial``) or left None.
    ``coverage``, when given, is filled with each agent's benchmark
    count (the value frontier only trusts full coverage). An agent with
    ``COMPOSITE_BENCHMARK`` counts as fully covered.
    """
    r = await session.execute(
        text(
            """
            WITH latest_per_pair AS (
                SELECT DISTINCT ON (br.agent_id, br.benchmark_id)
                    br.agent_id, br.benchmark_id, br.score
                FROM benchmark_results br
                ORDER BY br.agent_id, br.benchmark_id, br.captured_at DESC
            ),
            percentiles AS (
                SELECT
                    agent_id,
                    benchmark_id,
                    100.0 * PERCENT_RANK() OVER (
                        PARTITION BY benchmark_id ORDER BY score
                    ) AS pct
                FROM latest_per_pair
            )
            SELECT
                p.agent_id,
                CASE WHEN bool_or(b.name = :composite)
                     THEN GREATEST(count(*), :floor) ELSE count(*) END::int AS n,
                AVG(p.pct)::float AS mean_pct
            FROM percentiles p
            JOIN benchmarks b ON b.id = p.benchmark_id
            GROUP BY p.agent_id
            """
        ),
        {"composite": COMPOSITE_BENCHMARK, "floor": MIN_BENCHMARK_COVERAGE},
    )
    out: dict[UUID, float | None] = {}
    for row in r:
        agent_id, n, mean_pct = row[0], row[1], row[2]
        out[agent_id] = benchmark_quality(n, mean_pct, partial)
        if coverage is not None:
            coverage[agent_id] = int(n or 0)
    return out


async def _agent_benchmark_score(
    session: AsyncSession, agent_id: UUID, partial: bool = True
) -> float | None:
    """Mean percentile rank across the agent's benchmark coverage.

    For each benchmark the agent has been scored on, computes its
    percentile rank among the population of agents on that
    benchmark. Returns the mean percentile across the agent's
    benchmarks.

    This replaces a prior mean-of-normalised-scores formula which
    produced wrong head-to-head rankings whenever models had
    different benchmark coverage. The pathological case observed
    in prod: GPT-5.5 strictly beat GPT-5.1 on all 5 of their shared
    benchmarks (aa-coding, aa-intelligence, gpqa-diamond, ifbench,
    scicode), but GPT-5.1 outranked it because GPT-5.1 had 5 extra
    benchmarks (some inflated by the AA fractional bug, some
    genuinely easy like math/aime where most models score high).

    Percentile rank fixes this:

    * Coverage-robust — what matters is consistently beating peers
      on the benchmarks tested, not absolute score on a longer-or-
      shorter benchmark list.
    * Head-to-head consistent — if A beats B on every shared
      benchmark, A's mean percentile is >= B's.
    * Difficulty-adjusted — 60 on a hard benchmark (median 40) is
      worth more than 60 on a saturated one (median 90), because
      population-relative position is what the percentile captures.

    Coverage gate: same ``MIN_BENCHMARK_COVERAGE`` floor, through
    ``benchmark_quality`` (partial credit below it).
    """
    r = await session.execute(
        text(
            """
            WITH latest_per_pair AS (
                -- Latest score per (agent, benchmark). DISTINCT ON
                -- gives us one row per pair, keyed by the most recent
                -- captured_at within that pair.
                SELECT DISTINCT ON (br.agent_id, br.benchmark_id)
                    br.agent_id,
                    br.benchmark_id,
                    br.score
                FROM benchmark_results br
                ORDER BY br.agent_id, br.benchmark_id, br.captured_at DESC
            ),
            percentiles AS (
                -- Rank each (agent, benchmark) row within its benchmark's
                -- population. PERCENT_RANK gives 0 for the lowest score
                -- and 1 for the highest; multiply by 100 to surface as a
                -- 0-100 quality contribution.
                SELECT
                    agent_id,
                    benchmark_id,
                    100.0 * PERCENT_RANK() OVER (
                        PARTITION BY benchmark_id ORDER BY score
                    ) AS pct
                FROM latest_per_pair
            )
            SELECT
                CASE WHEN bool_or(b.name = :composite)
                     THEN GREATEST(count(*), :floor) ELSE count(*) END::int AS n,
                AVG(p.pct)::float AS mean_pct
            FROM percentiles p
            JOIN benchmarks b ON b.id = p.benchmark_id
            WHERE p.agent_id = :aid
            """
        ),
        {
            "aid": agent_id,
            "composite": COMPOSITE_BENCHMARK,
            "floor": MIN_BENCHMARK_COVERAGE,
        },
    )
    row = r.first()
    if row is None:
        return None
    n, mean_pct = row[0], row[1]
    return benchmark_quality(n, mean_pct, partial)


# ------------------------------------------------------------ value


# Price bases for the value score, preferred first. Cost per task
# counts the tokens a model actually spends (reasoning included), so it
# can reverse a per-token ranking: a model cheap per token that thinks
# for 10x as long costs more per answer. Per-token is the fallback
# because it covers every OpenRouter model, not just AA's.
VALUE_BASES: tuple[SignalSource, ...] = (
    SignalSource.AA_COST_PER_TASK,
    SignalSource.OPENROUTER_PRICE_BLENDED,
)


@dataclass
class ValueFrontier:
    """Cheapest price available at or above each Quality level.

    Built once per recompute batch from every admitted foundation model
    with full benchmark coverage. ``curves[basis]`` is ``(qualities,
    cheapest)`` sorted by quality, where ``cheapest[i]`` is the lowest
    price among models scoring at least ``qualities[i]`` — the
    price-quality Pareto frontier as a staircase. ``prices`` holds each
    foundation model's own latest price per basis.
    """

    curves: dict[SignalSource, tuple[list[float], list[float]]] = field(
        default_factory=dict
    )
    prices: dict[UUID, dict[SignalSource, float]] = field(default_factory=dict)

    def cheapest_at(
        self, basis: SignalSource, quality: float, tolerance: float
    ) -> float | None:
        """Lowest price among models with Quality >= ``quality - tolerance``.

        None when no measured model is that good: this one is ahead of
        everything comparable, so it is on the frontier.
        """
        qualities, cheapest = self.curves.get(basis, ([], []))
        i = bisect_left(qualities, quality - tolerance)
        return cheapest[i] if i < len(qualities) else None


def build_value_frontier(
    points: dict[UUID, float],
    prices: dict[UUID, dict[SignalSource, float]],
) -> ValueFrontier:
    """Frontier from ``points`` (agent → measured Quality of the models
    trusted to define it) and every model's ``prices``."""
    curves: dict[SignalSource, tuple[list[float], list[float]]] = {}
    for basis in VALUE_BASES:
        pairs = sorted(
            (q, prices[aid][basis])
            for aid, q in points.items()
            if prices.get(aid, {}).get(basis, 0) > 0
        )
        qualities = [q for q, _ in pairs]
        cheapest = [p for _, p in pairs]
        for i in range(len(cheapest) - 2, -1, -1):
            cheapest[i] = min(cheapest[i], cheapest[i + 1])
        curves[basis] = (qualities, cheapest)
    return ValueFrontier(curves=curves, prices=prices)


def value_score(price: float, cheapest: float | None) -> float:
    """100 on the frontier, minus 50 per 10x above the cheapest
    equal-or-better model: 10x = 50, 100x = 0."""
    if cheapest is None or price <= cheapest:
        return 100.0
    return max(0.0, min(100.0, 100.0 + 50.0 * math.log10(cheapest / price)))


def frontier_value(
    frontier: ValueFrontier,
    prices: dict[SignalSource, float],
    quality: float,
    tolerance: float,
) -> tuple[float, dict[str, Any]] | None:
    """Value score on the first basis that has both a price for this
    model and a comparable model on the frontier. None without a price.
    """
    priced = [(b, prices[b]) for b in VALUE_BASES if prices.get(b, 0) > 0]
    if not priced:
        return None
    for basis, price in priced:
        cheapest = frontier.cheapest_at(basis, quality, tolerance)
        if cheapest is not None:
            score = value_score(price, cheapest)
            return score, {
                "basis": basis.value,
                "price": price,
                "frontier_price": cheapest,
                "times_frontier": price / cheapest,
                "scaled": score,
            }
    basis, price = priced[0]
    return 100.0, {
        "basis": basis.value,
        "price": price,
        "frontier_price": None,
        "scaled": 100.0,
        "note": "no equal-or-better model measured",
    }


async def load_value_frontier(
    session: AsyncSession,
    benchmark_percentiles: dict[UUID, float | None] | None = None,
    coverage: dict[UUID, int] | None = None,
    partial: bool = True,
) -> ValueFrontier:
    """Latest prices for every foundation model, in one query, and the
    frontier over admitted ones with full benchmark coverage.

    Models below ``MIN_BENCHMARK_COVERAGE`` don't define it: their
    Quality is part prior, and one cheap model with a single lucky
    benchmark would mark every model below it down.
    """
    if benchmark_percentiles is None or coverage is None:
        coverage = {}
        benchmark_percentiles = await _all_agent_benchmark_percentiles(
            session, partial, coverage
        )
    r = await session.execute(
        text(
            """
            SELECT DISTINCT ON (s.agent_id, s.source)
                s.agent_id,
                s.source::text AS source,
                s.value::float AS value,
                a.eligibility_status = 'admitted' AS admitted
            FROM signals s
            JOIN agents a ON a.id = s.agent_id
            WHERE a.entity_kind = 'foundation_model'
              AND s.source IN ('aa_cost_per_task', 'openrouter_price_blended')
            ORDER BY s.agent_id, s.source, s.captured_at DESC
            """
        )
    )
    prices: dict[UUID, dict[SignalSource, float]] = {}
    admitted: set[UUID] = set()
    for row in r.mappings():
        if row["value"] is None or row["value"] <= 0:
            continue
        prices.setdefault(row["agent_id"], {})[SignalSource(row["source"])] = float(
            row["value"]
        )
        if row["admitted"]:
            admitted.add(row["agent_id"])
    points = {
        aid: q
        for aid, q in benchmark_percentiles.items()
        if q is not None
        and aid in admitted
        and coverage.get(aid, 0) >= MIN_BENCHMARK_COVERAGE
    }
    return build_value_frontier(points, prices)


async def _efficiency_value(
    session: AsyncSession,
    agent_id: UUID,
    excluded: set[SignalSource],
    quality: float | None,
    median_quality: float | None,
    frontier: ValueFrontier,
    settings: Settings,
    batch: ScoringBatch | None = None,
) -> tuple[float | None, dict[str, Any]]:
    """Efficiency as value for money, plus a share of speed.

    The model is placed on the Quality axis by its measured Quality, or
    by the headline's fill for an unmeasured one (``missing_pillar_factor``
    x median), so no data on capability can't buy a frontier position.
    No price means no value measure: the pillar is Unrated.
    """
    inputs: dict[str, Any] = {}
    prices: dict[SignalSource, float] = {}
    for basis in VALUE_BASES:
        raw = frontier.prices.get(agent_id, {}).get(basis)
        if basis in excluded:
            inputs[basis.value] = {"status": "excluded"}
        elif raw is None:
            inputs[basis.value] = {"status": "no_data"}
        else:
            prices[basis] = raw
            inputs[basis.value] = {"raw": raw}

    position, measured = quality, quality is not None
    if position is None and median_quality is not None and settings.missing_pillar_factor > 0:
        position = settings.missing_pillar_factor * median_quality
    value: float | None = None
    if position is not None:
        got = frontier_value(frontier, prices, position, settings.value_quality_tolerance)
        if got is not None:
            value, detail = got
            detail["quality_position"] = position
            detail["quality_measured"] = measured
            inputs["value"] = detail

    speed: float | None = None
    speed_src = SignalSource.OUTPUT_TOKENS_PER_SECOND
    if speed_src in excluded:
        inputs[speed_src.value] = {"status": "excluded"}
    else:
        raw_speed = await _latest_value(session, agent_id, speed_src, batch)
        if raw_speed is None:
            inputs[speed_src.value] = {"status": "no_data"}
        else:
            speed = scaled(raw_speed, speed_src)
            inputs[speed_src.value] = {
                "raw": raw_speed,
                "scaled": speed,
                "anchor": ANCHORS.get(speed_src),
            }

    if value is None:
        return None, inputs
    if speed is None:
        return value, inputs
    w = max(0.0, min(1.0, settings.efficiency_value_weight))
    return w * value + (1.0 - w) * speed, inputs


async def _agent_kind(session: AsyncSession, agent_id: UUID) -> str:
    r = await session.execute(
        text("SELECT entity_kind FROM agents WHERE id = :id"),
        {"id": agent_id},
    )
    row = r.first()
    return (row[0] if row and row[0] else "application")


async def _is_closed_source(session: AsyncSession, agent_id: UUID) -> bool:
    """Hand-listed closed-source product (discovery/scripts/seed_closed_source.py)."""
    r = await session.execute(
        text(
            "SELECT eligibility_reasons->>'closed_source' = 'true' "
            "FROM agents WHERE id = :id"
        ),
        {"id": agent_id},
    )
    return bool(r.scalar_one_or_none())


async def _agent_flags(session: AsyncSession, agent_id: UUID) -> dict[str, Any] | None:
    r = await session.execute(
        text("SELECT manipulation_flags FROM agents WHERE id = :id"),
        {"id": agent_id},
    )
    row = r.first()
    return row[0] if row and row[0] else None


def _active_flags(
    manipulation_flags: dict[str, Any] | None, ttl_days: int
) -> dict[str, Any]:
    """Flags still inside their review window.

    A flag is evidence for review, not a permanent verdict. Ingestion
    expires them the same way; re-checking here means a stale row can
    never keep excluding a signal. Entries without a parseable
    timestamp count as active.
    """
    if not manipulation_flags:
        return {}
    now = datetime.now(UTC)
    out: dict[str, Any] = {}
    for rule, entry in manipulation_flags.items():
        ts = entry.get("captured_at") if isinstance(entry, dict) else None
        if isinstance(ts, str):
            try:
                raised = datetime.fromisoformat(ts)
            except ValueError:
                raised = None
            if raised is not None:
                if raised.tzinfo is None:
                    raised = raised.replace(tzinfo=UTC)
                if now - raised > timedelta(days=ttl_days):
                    continue
        out[rule] = entry
    return out


def _excluded_sources(manipulation_flags: dict[str, Any] | None) -> set[SignalSource]:
    if not manipulation_flags:
        return set()
    out: set[SignalSource] = set()
    rule_to_sources: dict[str, list[SignalSource]] = {
        "star_spike_no_contrib_diversity": [SignalSource.GITHUB_STARS],
        "hf_surge_no_github": [SignalSource.HF_DOWNLOADS_30D],
        "coordinated_hn_posting": [
            SignalSource.HN_MENTIONS_7D,
            SignalSource.HN_POINTS_7D,
        ],
    }
    for rule in manipulation_flags:
        out.update(rule_to_sources.get(rule, []))
    return out


def _manipulation_resistance(manipulation_flags: dict[str, Any] | None) -> float:
    if not manipulation_flags:
        return 1.0
    n = len(manipulation_flags)
    return max(0.1, 1.0 - 0.25 * n)


# ----------------------------------------------------------- pillar calc


async def _pillar_value(
    session: AsyncSession,
    agent_id: UUID,
    pillar: str,
    sources: list[SignalSource],
    excluded: set[SignalSource],
    is_momentum: bool,
    benchmark_percentiles: dict[UUID, float | None] | None = None,
    groups: Sequence[SignalGroup] | None = None,
    batch: ScoringBatch | None = None,
) -> tuple[float | None, dict[str, Any]]:
    """Compute one pillar.

    Returns (score, inputs) where score is None if no contributing
    signal had a reading (the pillar is Unrated for this agent).
    inputs records each source we consulted with its raw value, the
    scaled contribution, and any reason it was skipped.

    ``benchmark_percentiles`` is the batch-precomputed lookup of
    mean-percentile-by-agent. When provided, the Quality pillar
    uses it as an O(1) dict read instead of running a fresh
    window-function query per agent. Falls back to the per-agent
    SQL when None (preserves single-agent test paths).

    ``groups``, when given, replaces the plain mean with
    ``combine_groups`` (used for Adoption).
    """
    inputs: dict[str, Any] = {}
    contributions: list[float] = []
    scaled_by_source: dict[SignalSource, float] = {}

    for src in sources:
        if src in excluded:
            inputs[src.value] = {"status": "excluded"}
            continue

        if pillar == "quality" and src == SignalSource.BENCHMARK_SCORE:
            # Quality is special: the score lives in benchmark_results,
            # not the signals table. Prefer the batch-precomputed dict
            # — the per-agent SQL alternative below scans the full
            # benchmark_results table with a window partition and
            # killed Neon's compute budget when called in a hot loop.
            if benchmark_percentiles is not None:
                value = benchmark_percentiles.get(agent_id)
            else:
                value = await _agent_benchmark_score(session, agent_id)
            if value is None:
                inputs[src.value] = {"status": "no_data"}
                continue
            contrib = scaled(value, src)
            inputs[src.value] = {
                "raw": value,
                "scaled": contrib,
                "anchor": "benchmark_max_score-normalized",
            }
            contributions.append(contrib)
            scaled_by_source[src] = contrib
            continue

        if is_momentum:
            now = await _latest_value(session, agent_id, src, batch)
            if now is None:
                inputs[src.value] = {"status": "no_data"}
                continue
            if now <= 0:
                # Nothing to have momentum in. Treating a zero reading
                # as "newly arrived" (60) or "unchanged" (50) handed
                # every model with no activity at all a synthetic 5–6
                # point headline and ranked it above Unrated.
                inputs[src.value] = {"now": now, "status": "zero"}
                continue
            then = await _value_at(
                session, agent_id, src, days_ago=MOMENTUM_DAYS, batch=batch
            )
            if then is None:
                # Signal arrived in the last 7 days. Small positive bias.
                contrib = 60.0
                inputs[src.value] = {
                    "now": now,
                    "then": None,
                    "scaled": contrib,
                    "note": "newly arrived signal",
                }
            else:
                contrib = scaled_roc(now, then)
                inputs[src.value] = {
                    "now": now,
                    "then": then,
                    "roc": (now - then) / max(then, 1.0),
                    "scaled": contrib,
                }
            contributions.append(contrib)
            continue

        # Default path: latest reading scaled against its anchor.
        value = await _latest_value(session, agent_id, src, batch)
        if value is None:
            inputs[src.value] = {"status": "no_data"}
            continue
        if src == SignalSource.MCP_REGISTRY_LISTED and value <= 0:
            # Not being an MCP server says nothing about adoption.
            inputs[src.value] = {"raw": value, "status": "not_listed"}
            continue
        contrib = scaled(value, src)
        inputs[src.value] = {
            "raw": value,
            "scaled": contrib,
            "anchor": ANCHORS.get(src),
        }
        contributions.append(contrib)
        scaled_by_source[src] = contrib

    if groups is not None:
        score, summary = combine_groups(scaled_by_source, groups)
        inputs["groups"] = summary
        return score, inputs
    if not contributions:
        return None, inputs
    return sum(contributions) / len(contributions), inputs


# ----------------------------------------------------------- public


PILLARS: tuple[str, ...] = ("adoption", "quality", "momentum", "community", "efficiency")

_population_cache: tuple[float, PopulationStats] | None = None


async def population_stats(
    session: AsyncSession, max_age_seconds: float = 0
) -> PopulationStats:
    """Median of each pillar per kind, over admitted agents rated on it.

    Signals are still scaled against absolute anchors; the medians are
    only used to fill a pillar an agent has no data for. One query over
    current_scores. With ``max_age_seconds`` > 0 a result that recent is
    reused, so the recompute's frequent small batches don't repeat it.
    """
    global _population_cache
    now = time.monotonic()
    if (
        max_age_seconds > 0
        and _population_cache is not None
        and now - _population_cache[0] < max_age_seconds
    ):
        return _population_cache[1]

    medians_sql = ",\n".join(
        f"percentile_cont(0.5) WITHIN GROUP (ORDER BY cs.{p}) AS {p}" for p in PILLARS
    )
    r = await session.execute(
        text(
            f"""
            SELECT
                CASE WHEN a.entity_kind = 'foundation_model'
                     THEN 'foundation_model' ELSE 'application' END AS kind,
                {medians_sql}
            FROM current_scores cs
            JOIN agents a ON a.id = cs.agent_id
            WHERE a.eligibility_status = 'admitted'
            GROUP BY 1
            """
        )
    )
    medians: dict[str, dict[str, float]] = {}
    for row in r.mappings():
        medians[str(row["kind"])] = {
            p: float(row[p]) for p in PILLARS if row[p] is not None
        }
    stats = PopulationStats(pillar_medians=medians)
    _population_cache = (now, stats)
    return stats


async def compute_for_agent(
    session: AsyncSession,
    agent_id: UUID,
    pop: PopulationStats,
    settings: Settings | None = None,
    benchmark_percentiles: dict[UUID, float | None] | None = None,
    value_frontier: ValueFrontier | None = None,
    batch: ScoringBatch | None = None,
) -> PillarScores:
    """Compute the headline + pillar scores for one agent.

    ``benchmark_percentiles`` is an optional batch-precomputed lookup
    of mean-percentile-by-agent. Callers running a recompute over
    many agents (``recompute_agents``) should compute
    it once with ``_all_agent_benchmark_percentiles`` and pass it in
    so the Quality pillar is an O(1) dict read per agent instead of
    a full window-function query per agent. ``value_frontier`` is the
    same idea for Efficiency (``load_value_frontier``); without it a
    foundation model loads one itself. ``batch`` holds every signal
    reading for the run; without it each one is a query.
    """
    settings = settings or get_settings()
    flags = _active_flags(
        batch.flags.get(agent_id) if batch else await _agent_flags(session, agent_id),
        settings.manipulation_flag_ttl_days
    )
    excluded = _excluded_sources(flags)
    resistance = _manipulation_resistance(flags)
    kind = (
        batch.kinds.get(agent_id, "application")
        if batch
        else await _agent_kind(session, agent_id)
    )
    pillar_map = _pillar_sources(kind)

    adoption, adoption_in = await _pillar_value(
        session, agent_id, "adoption", pillar_map["adoption"], excluded, False,
        benchmark_percentiles=benchmark_percentiles,
        batch=batch,
        groups=_adoption_groups(kind),
    )
    quality, quality_in = await _pillar_value(
        session, agent_id, "quality", pillar_map["quality"], excluded, False,
        benchmark_percentiles=benchmark_percentiles,
        batch=batch,
    )
    momentum, momentum_in = await _pillar_value(
        session, agent_id, "momentum", pillar_map["momentum"], excluded, True,
        benchmark_percentiles=benchmark_percentiles,
        batch=batch,
    )
    community, community_in = await _pillar_value(
        session, agent_id, "community", pillar_map["community"], excluded, False,
        benchmark_percentiles=benchmark_percentiles,
        batch=batch,
        groups=_community_groups(kind),
    )
    weight_kind = _weight_kind(kind)
    median_quality = pop.pillar_medians.get(weight_kind, {}).get("quality")
    if settings.efficiency_value_frontier and kind == "foundation_model":
        if value_frontier is None:
            value_frontier = await load_value_frontier(
                session, partial=settings.quality_partial_coverage
            )
        efficiency, efficiency_in = await _efficiency_value(
            session, agent_id, excluded, quality, median_quality,
            value_frontier, settings, batch,
        )
        if quality is None:
            # No benchmarks: being cheap shows value only for as much
            # capability as the fill assumes, as in fixed-anchor mode.
            efficiency = cap_efficiency(
                efficiency, None, median_quality,
                settings.missing_pillar_factor, efficiency_in,
            )
    else:
        # Fixed anchors. FM-only 5th pillar — empty list for
        # applications returns None: Unrated, not a fake zero.
        efficiency, efficiency_in = await _pillar_value(
            session,
            agent_id,
            "efficiency",
            pillar_map.get("efficiency", []),
            excluded,
            False,
            benchmark_percentiles=benchmark_percentiles,
            batch=batch,
        )
        if settings.efficiency_capped_by_quality:
            efficiency = cap_efficiency(
                efficiency,
                quality,
                median_quality,
                settings.missing_pillar_factor,
                efficiency_in,
            )

    pillars = PillarScores(
        adoption=adoption,
        quality=quality,
        momentum=momentum,
        community=community,
        efficiency=efficiency,
        manipulation_resistance=resistance,
        agent_score=None,
        inputs={
            "kind": kind,
            "adoption": adoption_in,
            "quality": quality_in,
            "momentum": momentum_in,
            "community": community_in,
            "efficiency": efficiency_in,
            "excluded": [s.value for s in excluded],
            "manipulation_flags": list(flags or {}),
        },
    )
    medians = pop.pillar_medians.get(weight_kind, {})
    missing_factor = settings.missing_pillar_factor
    closed_source = (
        agent_id in batch.closed_source if batch else await _is_closed_source(session, agent_id)
    )
    if kind != "foundation_model" and closed_source:
        missing_factor = settings.closed_source_missing_factor
        pillars.inputs["closed_source"] = True
        pillars.adoption = fill_missing_groups(
            pillars.adoption, medians.get("adoption"), adoption_in
        )
        pillars.community = fill_thin_community(
            pillars.community, medians.get("community"), community_in
        )
    headline = combine_pillars(
        {p: getattr(pillars, p) for p in PILLARS},
        pillar_weights(weight_kind, settings),
        medians,
        missing_factor,
    )
    pillars.agent_score = headline.score
    pillars.coverage = headline.coverage
    pillars.inputs["imputed"] = headline.imputed
    pillars.inputs["coverage"] = headline.coverage
    return pillars


def fill_missing_groups(
    score: float | None, median: float | None, inputs: dict[str, Any]
) -> float | None:
    """Adoption floor for a closed product measured on only some groups.

    A group with no data drops out and the rest carry the pillar. A
    closed product has no stars and often no public installs, so two
    mentions in a quiet week could be all it is judged on. If counting
    the missing groups as typical (the median) gives more, use that.
    Never less: a product with 2 million weekly installs shouldn't be
    pulled towards the median for having no stars.
    """
    groups = inputs.get("groups") or {}
    if score is None or median is None:
        return score
    measured = sum(g["weight"] for g in groups.values() if "status" not in g)
    missing = sum(
        g["weight"]
        for g in groups.values()
        if g.get("status") == "no_data" and not g.get("lift_only")
    )
    if measured <= 0 or missing <= 0 or score >= median:
        return score
    inputs["missing_groups_at_median"] = {"measured": score, "median": median}
    return float((measured * score + missing * median) / (measured + missing))


MIN_COMMUNITY_SIGNALS = 3


def fill_thin_community(
    community: float | None, median: float | None, inputs: dict[str, Any]
) -> float | None:
    """Community for a closed product measured on only one or two signals.

    Contributors and forks don't exist for it, so a busy week on Bluesky
    alone would score 100. Up to MIN_COMMUNITY_SIGNALS, the missing ones
    count as the median, the rule benchmarks already follow: unmeasured
    is typical, neither a penalty nor a bonus.
    """
    if community is None or median is None:
        return community
    n = sum(1 for v in inputs.values() if isinstance(v, dict) and "scaled" in v)
    missing = MIN_COMMUNITY_SIGNALS - n
    if n == 0 or missing <= 0:
        return community
    filled = (n * community + missing * median) / MIN_COMMUNITY_SIGNALS
    inputs["filled_to_three_signals"] = {"measured": community, "median": median}
    return filled


def cap_efficiency(
    efficiency: float | None,
    quality: float | None,
    median_quality: float | None,
    missing_factor: float,
    inputs: dict[str, Any] | None = None,
) -> float | None:
    """Efficiency can't exceed Quality: cheap counts as far as the model is good.

    Efficiency is price and speed alone, so before December 2026 a
    small, weak model scored 90+ on it and outranked frontier models
    on the headline (Qwen2.5 7B at Quality 52, Efficiency 96). Capping
    it at Quality makes it value for capability. An unmeasured Quality
    caps at the fill the headline would use for it (``missing_factor``
    times the median), so no data on capability can't mean no cap.
    """
    if efficiency is None:
        return None
    cap = quality
    if cap is None and median_quality is not None and missing_factor > 0:
        cap = missing_factor * median_quality
    if cap is None or efficiency <= cap:
        return efficiency
    if inputs is not None:
        inputs["capped_by_quality"] = {"uncapped": efficiency, "cap": cap}
    return cap


def pillar_weights(kind: str, settings: Settings) -> dict[str, float]:
    """Headline weight of each pillar for ``foundation_model`` or ``application``.

        Application    : 0.40 adoption + 0.20 quality
                       + 0.10 momentum + 0.30 community
        Foundation mdl : 0.20 adoption + 0.45 quality + 0.10 efficiency
                       + 0.10 momentum + 0.15 community

    Foundation models were 0.25 / 0.35 / 0.20 / 0.10 / 0.10 until
    December 2026, when price (Efficiency) could cancel most of a
    frontier model's Quality lead. See docs/fm-scoring-2026-12.md.

    Both sets sum to 1.0 so headlines stay on the 0-100 scale.
    Applications have no efficiency pillar, so its weight is 0.
    """
    if kind == "foundation_model":
        return {
            "adoption": settings.weight_fm_adoption,
            "quality": settings.weight_fm_quality,
            "momentum": settings.weight_fm_momentum,
            "community": settings.weight_fm_community,
            "efficiency": settings.weight_fm_efficiency,
        }
    return {
        "adoption": settings.weight_app_adoption,
        "quality": settings.weight_app_quality,
        "momentum": settings.weight_app_momentum,
        "community": settings.weight_app_community,
        "efficiency": 0.0,
    }


@dataclass(frozen=True)
class Headline:
    score: float | None
    coverage: float
    imputed: dict[str, float]


def combine_pillars(
    values: dict[str, float | None],
    weights: dict[str, float],
    medians: dict[str, float],
    missing_factor: float,
) -> Headline:
    """Weighted sum of the pillars, filling unmeasured ones.

    A pillar with no data counts at ``missing_factor`` times the kind's
    median for that pillar. Until December 2026 it counted as zero,
    which made the headline partly a measure of how much data we had:
    a heavily used model with one benchmark on file (Quality Unrated)
    could not pass 65 and ranked below little-used models with full
    coverage. A factor below 1 keeps measured beating unmeasured at
    the same level; 0 restores the old rule.

    ``coverage`` is the share of the total weight on measured pillars.
    Returns a None score only when every pillar is null, so those
    agents stay off the leaderboard.
    """
    if all(values.get(k) is None for k in weights):
        return Headline(score=None, coverage=0.0, imputed={})
    total_weight = sum(w for w in weights.values() if w > 0) or 1.0
    score = 0.0
    rated = 0.0
    imputed: dict[str, float] = {}
    for key, w in weights.items():
        if w <= 0:
            continue
        value = values.get(key)
        if value is not None:
            score += w * value
            rated += w
            continue
        median = medians.get(key)
        if median is not None and missing_factor > 0:
            fill = missing_factor * median
            imputed[key] = fill
            score += w * fill
    return Headline(score=score, coverage=rated / total_weight, imputed=imputed)


# ----------------------------------------------------------- persist


def _scores_equal(prev: Row[Any], pillars: PillarScores) -> bool:
    """Compare a stored score row to a freshly-computed PillarScores.

    Float-noise tolerance: anything within 0.01 of the prior on every
    pillar AND on the headline counts as unchanged. The chart resolution
    is one decimal place — a sub-0.01 movement is meaningless to a
    reader and isn't worth a row.
    """
    def eq(a: float | None, b: float | None) -> bool:
        if a is None and b is None:
            return True
        if a is None or b is None:
            return False
        return abs(float(a) - float(b)) < 0.01

    return (
        eq(prev.agent_score, pillars.agent_score)
        and eq(prev.adoption, pillars.adoption)
        and eq(prev.quality, pillars.quality)
        and eq(prev.momentum, pillars.momentum)
        and eq(prev.community, pillars.community)
        and eq(prev.efficiency, pillars.efficiency)
    )


# ----------------------------------------------------------- batch


def score_breakdown(pillars: PillarScores, settings: Settings) -> dict[str, Any]:
    """Each rated pillar's metrics, scores and shares, for the site."""
    kind = pillars.inputs["kind"]
    groups = {"adoption": _adoption_groups(kind), "community": _community_groups(kind)}
    return {
        pillar: pillar_breakdown(
            pillars.inputs[pillar],
            [
                (g.name, tuple(s.value for s in g.sources), g.combine == "best")
                for g in groups.get(pillar) or ()
            ],
            BREADTH_BONUS,
            1.0 - settings.efficiency_value_weight,
        )
        for pillar in PILLARS
        if getattr(pillars, pillar) is not None
    }


async def recompute_agents(
    session: AsyncSession,
    agent_ids: Iterable[UUID],
    redis_client: Any,
    settings: Settings | None = None,
) -> dict[str, int]:
    """Score agents and store the results that changed.

    Reads arrive in a handful of set-based queries, the formulas run in
    memory, and the writes go back in bulk, so the cost barely depends
    on how many agents there are.

    Unchanged scores aren't stored: without that every run wrote a row
    per agent and filled the database in days. An agent with no rated
    pillar gets no row either, since null headlines would pollute the
    24h deltas and the chart.
    """
    settings = settings or get_settings()
    ids = list(agent_ids)
    pop = await population_stats(
        session, max_age_seconds=settings.population_stats_ttl_seconds
    )
    coverage: dict[UUID, int] = {}
    benchmark_percentiles = await _all_agent_benchmark_percentiles(
        session, settings.quality_partial_coverage, coverage
    )
    value_frontier = (
        await load_value_frontier(session, benchmark_percentiles, coverage)
        if settings.efficiency_value_frontier
        else None
    )
    batch = await load_batch(session, ids, SignalSource, MAX_READING_AGE_DAYS)

    deduped = unrated = 0
    rows: list[tuple[UUID, dict[str, float | None]]] = []
    events: list[tuple[UUID, dict[str, Any]]] = []
    breakdowns: dict[UUID, dict[str, Any]] = {}
    for aid in ids:
        pillars = await compute_for_agent(
            session, aid, pop, settings,
            benchmark_percentiles=benchmark_percentiles,
            value_frontier=value_frontier,
            batch=batch,
        )
        if pillars.agent_score is None:
            unrated += 1
            continue
        breakdowns[aid] = score_breakdown(pillars, settings)
        previous = batch.previous.get(aid)
        if previous is not None and _scores_equal(previous, pillars):
            deduped += 1
            continue
        rows.append((aid, {f: getattr(pillars, f) for f in SCORE_FIELDS}))
        prior = float(previous.agent_score) if previous is not None else None
        if prior is None or _significant_change(prior, pillars.agent_score):
            events.append((aid, _score_changed(aid, batch.slugs.get(aid), prior, pillars)))

    await insert_scores(session, rows)
    await insert_score_events(session, events)
    await session.commit()
    await store_breakdowns(redis_client, breakdowns)
    # Announce only what is stored.
    for _, payload in events:
        await _publish_score_changed(redis_client, payload)

    out = {
        "recomputed": len(rows),
        "notable_changes": len(events),
        "deduped": deduped,
        "unrated": unrated,
    }
    log.info("scoring: %s", out)
    return out


def _significant_change(prior: float, now: float) -> bool:
    return abs(now - prior) >= 1.0


def _score_changed(
    agent_id: UUID, slug: str | None, prior: float | None, pillars: PillarScores
) -> dict[str, Any]:
    return {
        "kind": "score_changed",
        "agent_id": str(agent_id),
        "agent_slug": slug,
        "agent_score": pillars.agent_score,
        "prior": prior,
        "adoption": pillars.adoption,
        "quality": pillars.quality,
        "momentum": pillars.momentum,
        "community": pillars.community,
        "manipulation_resistance": pillars.manipulation_resistance,
    }


async def _publish_score_changed(redis_client: Any, payload: dict[str, Any]) -> None:
    body = json.dumps(payload)
    try:
        await redis_client.publish("events.global", body)
        if payload["agent_slug"]:
            await redis_client.publish(f"events.agent.{payload['agent_slug']}", body)
    except Exception as e:  # noqa: BLE001
        log.warning("redis publish (score_changed) failed: %s", e)


async def all_admitted_agent_ids(session: AsyncSession) -> list[UUID]:
    r = await session.execute(
        text("SELECT id FROM agents WHERE eligibility_status = 'admitted'")
    )
    return [row[0] for row in r]
