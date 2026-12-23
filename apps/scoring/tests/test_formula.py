"""Pure-function tests for the scoring formula (no database needed)."""
from __future__ import annotations

import math
from uuid import uuid4

import pytest
from scoring.compute import (
    ADOPTION_GROUPS_APPLICATION,
    ADOPTION_GROUPS_FOUNDATION_MODEL,
    COMMUNITY_GROUPS_FOUNDATION_MODEL,
    MIN_BENCHMARK_COVERAGE,
    PILLAR_SOURCES_APPLICATION,
    PILLAR_SOURCES_FOUNDATION_MODEL,
    VALUE_BASES,
    benchmark_quality,
    build_value_frontier,
    cap_efficiency,
    combine_groups,
    combine_pillars,
    fill_missing_groups,
    fill_thin_community,
    frontier_value,
    pillar_weights,
    scaled,
    value_score,
)
from scoring.config import Settings
from scoring.enums import SignalSource as S


def _scaled(readings: dict[S, float]) -> dict[S, float]:
    return {src: scaled(v, src) for src, v in readings.items()}


# ------------------------------------------------------------ adoption groups


def test_group_weights_sum_to_one():
    for groups in (
        ADOPTION_GROUPS_APPLICATION,
        ADOPTION_GROUPS_FOUNDATION_MODEL,
        COMMUNITY_GROUPS_FOUNDATION_MODEL,
    ):
        # A lift_only group may sit on top; the rest still make up the whole.
        assert sum(g.weight for g in groups if g.name != "traffic") == pytest.approx(1.0)


def test_adoption_sources_are_unchanged_by_grouping():
    """Grouping changes the arithmetic, not which signals feed Adoption."""
    assert set(PILLAR_SOURCES_APPLICATION["adoption"]) == {
        S.CRATES_DOWNLOADS_90D, S.DOCKER_PULLS_30D, S.GITHUB_MENTIONS_7D,
        S.GITHUB_STARS, S.HF_DOWNLOADS_30D, S.MCP_REGISTRY_LISTED,
        S.NEWS_MENTIONS_30D, S.NPM_WEEKLY, S.PRODUCTHUNT_UPVOTES,
        S.PYPI_MONTHLY, S.STACKOVERFLOW_QUESTIONS_7D, S.OPENROUTER_APP_TOKENS_30D,
    }
    assert set(PILLAR_SOURCES_FOUNDATION_MODEL["adoption"]) == {
        S.BLUESKY_MENTIONS_7D, S.GITHUB_MENTIONS_7D, S.GITHUB_REPOS_USING_MODEL,
        S.GITHUB_STARS, S.HF_DOWNLOADS_30D, S.HN_MENTIONS_7D,
        S.NEWS_MENTIONS_30D, S.OPENROUTER_TOKEN_VOLUME_30D,
    }


def test_second_install_channel_never_lowers_adoption():
    """An npm package with 20k weekly installs that also ships a small
    PyPI wrapper used to lose points; now the wrapper adds a little."""
    npm_only, _ = combine_groups(
        _scaled({S.NPM_WEEKLY: 20_000, S.GITHUB_STARS: 3_000}),
        ADOPTION_GROUPS_APPLICATION,
    )
    with_pypi, summary = combine_groups(
        _scaled({S.NPM_WEEKLY: 20_000, S.PYPI_MONTHLY: 200, S.GITHUB_STARS: 3_000}),
        ADOPTION_GROUPS_APPLICATION,
    )
    assert npm_only is not None and with_pypi is not None
    assert with_pypi > npm_only
    installs = summary["installs"]["score"]
    expected = scaled(20_000, S.NPM_WEEKLY) + 0.1 * scaled(200, S.PYPI_MONTHLY)
    assert installs == pytest.approx(expected)


def test_best_group_caps_at_100():
    score, summary = combine_groups(
        _scaled({S.NPM_WEEKLY: 1e9, S.PYPI_MONTHLY: 1e9, S.DOCKER_PULLS_30D: 1e9}),
        ADOPTION_GROUPS_APPLICATION,
    )
    assert summary["installs"]["score"] == 100.0
    assert score == 100.0


def test_missing_groups_drop_out():
    """A closed model with only token volume is scored on tokens alone."""
    score, summary = combine_groups(
        _scaled({S.OPENROUTER_TOKEN_VOLUME_30D: 1e12}),
        ADOPTION_GROUPS_FOUNDATION_MODEL,
    )
    assert score == pytest.approx(scaled(1e12, S.OPENROUTER_TOKEN_VOLUME_30D))
    assert summary["downloads"]["status"] == "no_data"
    assert combine_groups({}, ADOPTION_GROUPS_FOUNDATION_MODEL)[0] is None


def test_fm_talk_is_one_fifth_of_adoption():
    """Four chatter signals used to be half of a model's Adoption. Now
    they share one group worth 0.20, against 0.40 for tokens."""
    readings = {
        S.OPENROUTER_TOKEN_VOLUME_30D: 1e12,
        S.GITHUB_REPOS_USING_MODEL: 1_000,
        S.HN_MENTIONS_7D: 500,
        S.BLUESKY_MENTIONS_7D: 500,
        S.GITHUB_MENTIONS_7D: 500,
        S.NEWS_MENTIONS_30D: 5_000,
    }
    sc = _scaled(readings)
    score, _ = combine_groups(sc, ADOPTION_GROUPS_FOUNDATION_MODEL)
    talk = (
        sc[S.HN_MENTIONS_7D] + sc[S.BLUESKY_MENTIONS_7D]
        + sc[S.GITHUB_MENTIONS_7D] + sc[S.NEWS_MENTIONS_30D]
    ) / 4
    expected = (
        0.40 * sc[S.OPENROUTER_TOKEN_VOLUME_30D]
        + 0.25 * sc[S.GITHUB_REPOS_USING_MODEL]
        + 0.20 * talk
    ) / 0.85
    assert score == pytest.approx(expected)


# ------------------------------------------------------------------ headline


FM_WEIGHTS = pillar_weights("foundation_model", Settings())
APP_WEIGHTS = pillar_weights("application", Settings())
FM_MEDIANS = {"adoption": 40.0, "quality": 50.0, "momentum": 50.0,
              "community": 20.0, "efficiency": 60.0}


def test_weights_sum_to_one():
    assert sum(FM_WEIGHTS.values()) == pytest.approx(1.0)
    assert sum(APP_WEIGHTS.values()) == pytest.approx(1.0)
    assert APP_WEIGHTS["efficiency"] == 0.0


def test_missing_pillar_counts_at_factor_times_median():
    values = {"adoption": 80.0, "quality": None, "momentum": 60.0,
              "community": 30.0, "efficiency": 70.0}
    h = combine_pillars(values, FM_WEIGHTS, FM_MEDIANS, 0.75)
    w = FM_WEIGHTS
    flat = (w["adoption"] * 80 + w["momentum"] * 60
            + w["community"] * 30 + w["efficiency"] * 70)
    assert h.score == pytest.approx(flat + w["quality"] * 0.75 * 50.0)
    assert h.coverage == pytest.approx(1.0 - w["quality"])
    assert h.imputed == {"quality": pytest.approx(37.5)}


def test_factor_zero_is_the_old_flat_sum():
    values = {"adoption": 80.0, "quality": None, "momentum": 60.0,
              "community": None, "efficiency": 70.0}
    h = combine_pillars(values, FM_WEIGHTS, FM_MEDIANS, 0.0)
    w = FM_WEIGHTS
    assert h.score == pytest.approx(
        w["adoption"] * 80 + w["momentum"] * 60 + w["efficiency"] * 70
    )
    assert h.imputed == {}


def test_no_medians_means_missing_counts_as_zero():
    values = {"adoption": 50.0, "quality": None, "momentum": None,
              "community": None, "efficiency": None}
    h = combine_pillars(values, APP_WEIGHTS, {}, 0.75)
    assert h.score == pytest.approx(0.40 * 50)
    assert h.coverage == pytest.approx(0.40)


def test_all_null_stays_unrated():
    values = dict.fromkeys(FM_WEIGHTS)
    h = combine_pillars(values, FM_WEIGHTS, FM_MEDIANS, 0.75)
    assert h.score is None
    assert h.coverage == 0.0


def test_measured_at_median_beats_unmeasured():
    """With a factor below 1, data at the median still outranks no data."""
    base = {"adoption": 60.0, "momentum": 50.0, "community": 20.0, "efficiency": 60.0}
    measured = combine_pillars({**base, "quality": 50.0}, FM_WEIGHTS, FM_MEDIANS, 0.75)
    unmeasured = combine_pillars({**base, "quality": None}, FM_WEIGHTS, FM_MEDIANS, 0.75)
    assert measured.score is not None and unmeasured.score is not None
    assert measured.score > unmeasured.score
    assert measured.coverage == pytest.approx(1.0)


def test_application_efficiency_is_ignored():
    values = {"adoption": 50.0, "quality": 50.0, "momentum": 50.0,
              "community": 50.0, "efficiency": None}
    h = combine_pillars(values, APP_WEIGHTS, {"efficiency": 90.0}, 0.75)
    assert h.score == pytest.approx(50.0)
    assert h.coverage == pytest.approx(1.0)
    assert h.imputed == {}


# ------------------------------------------------------- FM community


def test_fm_community_sources_are_the_groups():
    assert PILLAR_SOURCES_FOUNDATION_MODEL["community"] == [
        src for g in COMMUNITY_GROUPS_FOUNDATION_MODEL for src in g.sources
    ]
    assert S.LMARENA_VOTES in PILLAR_SOURCES_FOUNDATION_MODEL["community"]
    assert S.HF_DERIVATIVE_MODELS in PILLAR_SOURCES_FOUNDATION_MODEL["community"]


def test_closed_model_community_is_its_votes():
    """No Hub repo: the builders group drops out and votes carry the pillar."""
    sc = _scaled({S.LMARENA_VOTES: 30_000})
    score, summary = combine_groups(sc, COMMUNITY_GROUPS_FOUNDATION_MODEL)
    assert score == pytest.approx(sc[S.LMARENA_VOTES])
    assert summary["builders"]["status"] == "no_data"


def test_open_model_community_averages_voters_and_builders():
    sc = _scaled({
        S.LMARENA_VOTES: 30_000,
        S.HF_DERIVATIVE_MODELS: 400,
        S.HF_LIKES: 1_000,
    })
    score, _ = combine_groups(sc, COMMUNITY_GROUPS_FOUNDATION_MODEL)
    builders = (sc[S.HF_DERIVATIVE_MODELS] + sc[S.HF_LIKES]) / 2
    assert score == pytest.approx((sc[S.LMARENA_VOTES] + builders) / 2)


def test_community_anchors_score_50_at_the_anchor():
    assert scaled(3_000, S.LMARENA_VOTES) == pytest.approx(50.0)
    assert scaled(100, S.HF_DERIVATIVE_MODELS) == pytest.approx(50.0)
    assert scaled(150_000, S.LMARENA_VOTES) > scaled(30_000, S.LMARENA_VOTES) > 50


# ------------------------------------------------------- FM capability


def test_quality_is_the_largest_fm_weight():
    assert max(FM_WEIGHTS, key=lambda k: FM_WEIGHTS[k]) == "quality"
    assert FM_WEIGHTS["quality"] > 2 * FM_WEIGHTS["efficiency"]


def test_frontier_model_beats_cheap_mid_tier_model():
    """The board's old failure: price cancelling a capability lead.

    Live December 2026 numbers, rounded: Claude Opus 5.5 (Quality 99,
    Efficiency 43) against a cheap mid-tier model (Quality 72,
    Efficiency 96), equal elsewhere. The old weights put the cheap
    model ahead; the new ones don't.
    """
    rest = {"adoption": 47.0, "momentum": 50.0, "community": 60.0}
    frontier = {**rest, "quality": 99.0, "efficiency": 43.0}
    cheap = {**rest, "quality": 72.0, "efficiency": 96.0}
    old = {"adoption": 0.25, "quality": 0.35, "momentum": 0.10,
           "community": 0.10, "efficiency": 0.20}
    assert (combine_pillars(cheap, old, {}, 0.75).score
            > combine_pillars(frontier, old, {}, 0.75).score)
    assert (combine_pillars(frontier, FM_WEIGHTS, {}, 0.75).score
            > combine_pillars(cheap, FM_WEIGHTS, {}, 0.75).score)


def test_efficiency_capped_at_quality():
    inputs: dict = {}
    assert cap_efficiency(96.0, 52.0, 55.0, 0.75, inputs) == 52.0
    assert inputs["capped_by_quality"] == {"uncapped": 96.0, "cap": 52.0}
    # Below the cap it is untouched, and nothing is recorded.
    inputs = {}
    assert cap_efficiency(43.0, 99.0, 55.0, 0.75, inputs) == 43.0
    assert inputs == {}


def test_efficiency_cap_without_quality_uses_the_fill():
    assert cap_efficiency(90.0, None, 60.0, 0.75) == pytest.approx(45.0)
    # No median and no factor: nothing to cap against.
    assert cap_efficiency(90.0, None, None, 0.75) == 90.0
    assert cap_efficiency(90.0, None, 60.0, 0.0) == 90.0
    assert cap_efficiency(None, 80.0, 60.0, 0.75) is None


def test_benchmark_quality_at_full_coverage_is_the_mean():
    assert benchmark_quality(MIN_BENCHMARK_COVERAGE, 83.0) == 83.0
    assert benchmark_quality(7, 61.5) == 61.5


def test_benchmark_quality_partial_coverage_pulls_toward_average():
    # One top result: (100 + 50 + 50) / 3.
    assert benchmark_quality(1, 100.0) == pytest.approx(200.0 / 3)
    assert benchmark_quality(2, 80.0) == pytest.approx((160.0 + 50.0) / 3)
    # The old rule leaves these Unrated.
    assert benchmark_quality(1, 100.0, partial=False) is None
    assert benchmark_quality(0, None) is None
    assert benchmark_quality(None, 70.0) is None


def test_one_benchmark_cannot_outrank_a_proven_model():
    """Why the floor existed: one LMArena row put a model at 98.1."""
    assert benchmark_quality(1, 98.1) < benchmark_quality(3, 75.0)


# ------------------------------------------------------- value frontier

TASK = S.AA_COST_PER_TASK
TOKEN = S.OPENROUTER_PRICE_BLENDED


def test_value_score_is_log_distance_from_frontier():
    assert value_score(1.0, 1.0) == 100.0
    assert value_score(0.5, 1.0) == 100.0  # cheaper than the frontier
    assert value_score(10.0, 1.0) == pytest.approx(50.0)
    assert value_score(100.0, 1.0) == 0.0
    assert value_score(1000.0, 1.0) == 0.0
    assert value_score(3.0, None) == 100.0  # nothing comparable


def test_cost_per_task_is_preferred_over_per_token():
    assert VALUE_BASES[0] == TASK


def _frontier():
    frontier_model, mid, cheap, weak = (uuid4() for _ in range(4))
    points = {frontier_model: 95.0, mid: 80.0, cheap: 79.0, weak: 40.0}
    prices = {
        frontier_model: {TOKEN: 3.0, TASK: 1.20},
        mid: {TOKEN: 2.0},
        cheap: {TOKEN: 0.2, TASK: 0.05},
        weak: {TOKEN: 0.02, TASK: 0.01},
    }
    return build_value_frontier(points, prices), (frontier_model, mid, cheap, weak)


def test_frontier_model_is_judged_against_peers_not_cheap_models():
    """Paying for the best has no cheaper equal-or-better alternative."""
    f, (top, *_rest) = _frontier()
    score, detail = frontier_value(f, f.prices[top], 95.0, 2.0)
    assert score == 100.0
    assert detail["basis"] == TASK.value


def test_mid_model_pays_for_a_cheaper_equal_model():
    """80 vs 79 is inside the tolerance, so the $0.20 model is the bar."""
    f, (_top, mid, _cheap, _weak) = _frontier()
    score, detail = frontier_value(f, f.prices[mid], 80.0, 2.0)
    # No task cost for `mid`: falls back to per-token, 10x the frontier.
    assert detail["basis"] == TOKEN.value
    assert detail["frontier_price"] == pytest.approx(0.2)
    assert score == pytest.approx(50.0)
    # With no tolerance the 79 model no longer compares, and `mid` is
    # the cheapest model at 80 or above.
    assert frontier_value(f, f.prices[mid], 80.0, 0.0)[0] == 100.0


def test_task_basis_falls_back_when_no_peer_has_task_cost():
    f, _ = _frontier()
    # A model at Quality 85 with a task cost: no 83+ model but the
    # frontier one has task cost, so it compares on task cost.
    score, detail = frontier_value(f, {TASK: 2.4, TOKEN: 3.0}, 85.0, 2.0)
    assert detail["basis"] == TASK.value
    assert score == pytest.approx(100.0 + 50.0 * math.log10(0.5))


def test_no_price_means_no_value():
    f, _ = _frontier()
    assert frontier_value(f, {}, 70.0, 2.0) is None


def test_unpriced_or_unlisted_models_dont_define_the_frontier():
    a, b = uuid4(), uuid4()
    f = build_value_frontier({a: 90.0, b: 90.0}, {a: {TOKEN: 1.0}})
    assert f.cheapest_at(TOKEN, 90.0, 0.0) == 1.0
    assert f.cheapest_at(TASK, 90.0, 0.0) is None
    assert f.cheapest_at(TOKEN, 95.0, 2.0) is None  # better than all


# ------------------------------------------------ traffic and closed source


def test_traffic_can_raise_adoption_and_never_lower_it():
    base = {S.NPM_WEEKLY: 20_000, S.GITHUB_STARS: 3_000}
    without, _ = combine_groups(_scaled(base), ADOPTION_GROUPS_APPLICATION)
    low, low_summary = combine_groups(
        _scaled({**base, S.OPENROUTER_APP_TOKENS_30D: 50}), ADOPTION_GROUPS_APPLICATION
    )
    high, _ = combine_groups(
        _scaled({**base, S.OPENROUTER_APP_TOKENS_30D: 1e12}), ADOPTION_GROUPS_APPLICATION
    )
    assert without is not None and high is not None
    assert low == pytest.approx(without)
    assert low_summary["traffic"]["status"] == "not_counted"
    assert high > without


def test_model_listed_in_the_traffic_feed_never_scores_below_one_that_is_not():
    base = {S.GITHUB_REPOS_USING_MODEL: 50_000, S.HN_MENTIONS_7D: 500}
    without, _ = combine_groups(_scaled(base), ADOPTION_GROUPS_FOUNDATION_MODEL)
    listed, _ = combine_groups(
        _scaled({**base, S.OPENROUTER_TOKEN_VOLUME_30D: 1_000}),
        ADOPTION_GROUPS_FOUNDATION_MODEL,
    )
    assert listed == pytest.approx(without)


def test_closed_source_adoption_floor():
    """Two quiet mentions aren't the whole story; big installs are."""
    quiet = _scaled({S.NEWS_MENTIONS_30D: 0, S.PRODUCTHUNT_UPVOTES: 1})
    score, groups = combine_groups(quiet, ADOPTION_GROUPS_APPLICATION)
    assert score is not None and score < 16.0
    filled = fill_missing_groups(score, 16.0, {"groups": groups})
    assert filled is not None and score < filled < 16.0

    busy = _scaled({S.NPM_WEEKLY: 2_000_000})
    score, groups = combine_groups(busy, ADOPTION_GROUPS_APPLICATION)
    assert fill_missing_groups(score, 16.0, {"groups": groups}) == score
    assert fill_missing_groups(None, 16.0, {}) is None


def test_closed_source_community_shrinks_towards_the_median():
    one = {"bluesky_mentions_7d": {"raw": 900, "scaled": 100.0},
           "github_forks": {"status": "no_data"}}
    assert fill_thin_community(100.0, 18.0, dict(one)) == pytest.approx((100 + 36) / 3)
    three = {k: {"scaled": 50.0} for k in ("a", "b", "c")}
    assert fill_thin_community(50.0, 18.0, three) == 50.0
    assert fill_thin_community(None, 18.0, {}) is None
