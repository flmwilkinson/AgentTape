"""Pure-function tests for the scoring formula (no database needed)."""
from __future__ import annotations

import pytest
from scoring.compute import (
    ADOPTION_GROUPS_APPLICATION,
    ADOPTION_GROUPS_FOUNDATION_MODEL,
    PILLAR_SOURCES_APPLICATION,
    PILLAR_SOURCES_FOUNDATION_MODEL,
    combine_groups,
    combine_pillars,
    pillar_weights,
    scaled,
)
from scoring.config import Settings
from scoring.enums import SignalSource as S


def _scaled(readings: dict[S, float]) -> dict[S, float]:
    return {src: scaled(v, src) for src, v in readings.items()}


# ------------------------------------------------------------ adoption groups


def test_group_weights_sum_to_one():
    for groups in (ADOPTION_GROUPS_APPLICATION, ADOPTION_GROUPS_FOUNDATION_MODEL):
        assert sum(g.weight for g in groups) == pytest.approx(1.0)


def test_adoption_sources_are_unchanged_by_grouping():
    """Grouping changes the arithmetic, not which signals feed Adoption."""
    assert set(PILLAR_SOURCES_APPLICATION["adoption"]) == {
        S.CRATES_DOWNLOADS_90D, S.DOCKER_PULLS_30D, S.GITHUB_MENTIONS_7D,
        S.GITHUB_STARS, S.HF_DOWNLOADS_30D, S.MCP_REGISTRY_LISTED,
        S.NEWS_MENTIONS_30D, S.NPM_WEEKLY, S.PRODUCTHUNT_UPVOTES,
        S.PYPI_MONTHLY, S.STACKOVERFLOW_QUESTIONS_7D,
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
    flat = 0.25 * 80 + 0.10 * 60 + 0.10 * 30 + 0.20 * 70
    assert h.score == pytest.approx(flat + 0.35 * 0.75 * 50.0)
    assert h.coverage == pytest.approx(0.65)
    assert h.imputed == {"quality": pytest.approx(37.5)}


def test_factor_zero_is_the_old_flat_sum():
    values = {"adoption": 80.0, "quality": None, "momentum": 60.0,
              "community": None, "efficiency": 70.0}
    h = combine_pillars(values, FM_WEIGHTS, FM_MEDIANS, 0.0)
    assert h.score == pytest.approx(0.25 * 80 + 0.10 * 60 + 0.20 * 70)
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
