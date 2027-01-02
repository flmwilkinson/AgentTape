"""Score computation tests against a real Postgres + the apps/api schema.

We seed deterministic fixtures (100 mock agents with adoption + community
signals; 30 of them on a benchmark) and verify:

- Pillar math is in [0, 100], headline is in [0, 100], all four are
  always persisted (one row per recompute, never partial).
- Quality is null for unrated agents and the 30% weight is redistributed.
- Manipulation-flagged signals are excluded; manipulation_resistance < 1.
- Re-running the recompute over the same data is rank-stable: the top-10
  list is identical between two consecutive recomputes.
- A signal change for one agent flips the rank in the expected direction.
"""
from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from scoring.compute import (
    compute_for_agent,
    population_stats,
    recompute_agents,
)
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_reset_data")]


# ---------------------------------------------------------------- fixtures


async def _seed_population(session, n: int = 100) -> list[uuid.UUID]:
    """Build a deterministic 100-agent population with adoption + community signals.

    Agent index ``i`` gets stars = 100*i, hf_downloads_30d = 50*i,
    contributors = i, hn_points_7d = 5*i. So rank correlates exactly
    with index — easy to assert on.
    """
    from tests.conftest import add_signal, make_agent  # type: ignore

    rng = random.Random(0xA8E)
    agent_ids: list[uuid.UUID] = []
    for i in range(n):
        aid = await make_agent(session, slug=f"agent-{i:03d}")
        agent_ids.append(aid)
        await add_signal(session, aid, "github_stars", 100.0 * i)
        await add_signal(session, aid, "hf_downloads_30d", 50.0 * i)
        await add_signal(session, aid, "github_contributors", float(i))
        await add_signal(session, aid, "hn_points_7d", float(5 * i))
        # A bit of jitter so ties don't dominate.
        await add_signal(
            session,
            aid,
            "github_forks",
            float(rng.randint(0, 50)),
        )
    await session.commit()
    return agent_ids


# ---------------------------------------------------------------- pillars


async def test_pillars_in_range_and_persisted(
    session, settings_with_db, redis_client
):
    aids = await _seed_population(session, 50)
    stats = await recompute_agents(session, aids, redis_client, settings_with_db)
    assert stats["recomputed"] == 50

    rows = (
        await session.execute(
            text(
                "SELECT agent_id, agent_score, adoption, momentum, community, "
                "manipulation_resistance FROM scores"
            )
        )
    ).all()
    assert len(rows) == 50
    for _, headline, adoption, momentum, community, mr in rows:
        for v in (headline, adoption, community):
            assert 0.0 <= float(v) <= 100.0
        # Agent 0 has only zero readings: no activity, no momentum.
        assert momentum is None or 0.0 <= float(momentum) <= 100.0
        assert 0.0 <= float(mr) <= 1.0


async def test_quality_null_for_unrated_agents(
    session, settings_with_db, redis_client
):
    aids = await _seed_population(session, 10)
    await recompute_agents(session, aids, redis_client, settings_with_db)
    quality_count = (
        await session.execute(
            text("SELECT count(*) FROM scores WHERE quality IS NULL")
        )
    ).scalar_one()
    # No agent had any benchmark_results — every quality is null.
    assert quality_count == 10


async def test_quality_set_when_benchmark_present(
    session, settings_with_db, redis_client
):
    from tests.conftest import add_benchmark_result, add_signal, make_agent  # type: ignore

    aids = []
    for i in range(20):
        aid = await make_agent(session, slug=f"a-{i:02d}")
        aids.append(aid)
        await add_signal(session, aid, "github_stars", 100.0 * i)
    # Half on benchmarks, half not. Three each to clear
    # MIN_BENCHMARK_COVERAGE.
    for i, aid in enumerate(aids):
        if i % 2 == 0:
            for b in ("synthbench-v1", "synthbench-v2", "synthbench-v3"):
                await add_benchmark_result(session, aid, b, 50.0 + i)
    await session.commit()

    await recompute_agents(session, aids, redis_client, settings_with_db)
    rated = (
        await session.execute(
            text("SELECT count(*) FROM scores WHERE quality IS NOT NULL")
        )
    ).scalar_one()
    unrated = (
        await session.execute(
            text("SELECT count(*) FROM scores WHERE quality IS NULL")
        )
    ).scalar_one()
    assert rated == 10
    assert unrated == 10


# ----------------------------------------------------- manipulation


async def test_manipulation_flags_exclude_signals(
    session, settings_with_db, redis_client
):
    """An agent with high stars + a star-spike flag should NOT get adoption credit for stars."""
    from tests.conftest import add_signal, make_agent  # type: ignore

    # Two agents with identical stars. Only one is flagged.
    flagged = await make_agent(
        session,
        slug="flagged-agent",
        manipulation_flags={"star_spike_no_contrib_diversity": {"reason": "x"}},
    )
    clean = await make_agent(session, slug="clean-agent")
    for aid in (flagged, clean):
        await add_signal(session, aid, "github_stars", 1_000_000)
        await add_signal(session, aid, "hf_downloads_30d", 1.0)

    # A few decoy agents for population stats.
    for i in range(5):
        a = await make_agent(session, slug=f"decoy-{i}")
        await add_signal(session, a, "github_stars", 10.0)
        await add_signal(session, a, "hf_downloads_30d", 10.0)
    await session.commit()

    pop = await population_stats(session)
    flagged_pillars = await compute_for_agent(session, flagged, pop, settings_with_db)
    clean_pillars = await compute_for_agent(session, clean, pop, settings_with_db)

    # The flagged agent had its stars excluded so adoption should be lower.
    assert flagged_pillars.adoption < clean_pillars.adoption
    # Manipulation resistance reflects the flag.
    assert flagged_pillars.manipulation_resistance < 1.0
    assert clean_pillars.manipulation_resistance == 1.0


# --------------------------------------------------------- rank stability


async def test_top_10_stable_between_recomputes(
    session, settings_with_db, redis_client
):
    aids = await _seed_population(session, 100)
    await recompute_agents(session, aids, redis_client, settings_with_db)
    top_a = (
        await session.execute(
            text(
                "SELECT agent_id FROM current_scores ORDER BY agent_score DESC LIMIT 10"
            )
        )
    ).all()

    # Re-run with no signal changes.
    await recompute_agents(session, aids, redis_client, settings_with_db)
    top_b = (
        await session.execute(
            text(
                "SELECT agent_id FROM current_scores ORDER BY agent_score DESC LIMIT 10"
            )
        )
    ).all()

    assert [r[0] for r in top_a] == [r[0] for r in top_b]


async def test_signal_bump_lifts_agent(session, settings_with_db, redis_client):
    """Bump one mid-rank agent's stars by 100x; it should overtake higher-ranked peers."""
    from tests.conftest import add_signal  # type: ignore

    aids = await _seed_population(session, 50)
    await recompute_agents(session, aids, redis_client, settings_with_db)
    rank_before = await _rank_of(session, aids[10])

    await add_signal(session, aids[10], "github_stars", 100_000.0)
    await session.commit()
    await recompute_agents(session, aids, redis_client, settings_with_db)
    rank_after = await _rank_of(session, aids[10])

    assert rank_after < rank_before  # lower rank number = higher position


async def _rank_of(session, agent_id: uuid.UUID) -> int:
    rows = (
        await session.execute(
            text(
                "SELECT agent_id FROM current_scores ORDER BY agent_score DESC"
            )
        )
    ).all()
    for i, (aid,) in enumerate(rows, start=1):
        if aid == agent_id:
            return i
    return 10**9


# ------------------------------------------------------ flags + momentum


def test_active_flags_drops_entries_past_ttl():
    from datetime import UTC, datetime, timedelta

    from scoring.compute import _active_flags, _excluded_sources
    from scoring.enums import SignalSource

    now = datetime.now(UTC)
    flags = {
        "coordinated_hn_posting": {"captured_at": (now - timedelta(days=20)).isoformat()},
        "hf_surge_no_github": {"captured_at": (now - timedelta(days=2)).isoformat()},
        "star_spike_no_contrib_diversity": {"reason": "legacy, no timestamp"},
    }
    active = _active_flags(flags, ttl_days=14)
    assert set(active) == {"hf_surge_no_github", "star_spike_no_contrib_diversity"}
    assert SignalSource.HN_MENTIONS_7D not in _excluded_sources(active)
    assert _active_flags(None, ttl_days=14) == {}


async def test_momentum_ignores_zero_readings(session, settings_with_db, redis_client):
    """No momentum in no activity: a model whose only readings are 0
    stays Unrated on Momentum instead of collecting the 60-point
    'newly arrived' bias."""
    from tests.conftest import add_signal, make_agent  # type: ignore

    silent = await make_agent(session, slug="silent-agent")
    await add_signal(session, silent, "github_stars", 0.0)
    await add_signal(session, silent, "hn_mentions_7d", 0.0)
    fresh = await make_agent(session, slug="fresh-agent")
    await add_signal(session, fresh, "github_stars", 100.0)
    await session.commit()

    pop = await population_stats(session)
    assert (await compute_for_agent(session, silent, pop, settings_with_db)).momentum is None
    assert (await compute_for_agent(session, fresh, pop, settings_with_db)).momentum == 60.0


# ------------------------------------------------- adoption + headline v2


async def test_mcp_not_listed_is_no_data(session, settings_with_db):
    """Not being an MCP server no longer drags Adoption down."""
    from tests.conftest import add_signal, make_agent  # type: ignore

    plain = await make_agent(session, slug="plain-agent")
    unlisted = await make_agent(session, slug="unlisted-agent")
    listed = await make_agent(session, slug="listed-agent")
    for aid in (plain, unlisted, listed):
        await add_signal(session, aid, "github_stars", 5_000.0)
    await add_signal(session, unlisted, "mcp_registry_listed", 0.0)
    await add_signal(session, listed, "mcp_registry_listed", 1.0)
    await session.commit()

    pop = await population_stats(session)
    a_plain = (await compute_for_agent(session, plain, pop, settings_with_db)).adoption
    a_unlisted = (await compute_for_agent(session, unlisted, pop, settings_with_db)).adoption
    a_listed = (await compute_for_agent(session, listed, pop, settings_with_db)).adoption
    assert a_plain is not None and a_listed is not None
    assert a_unlisted == pytest.approx(a_plain)
    assert a_listed > a_plain


async def test_missing_pillar_filled_from_population_median(
    session, settings_with_db, redis_client
):
    """Once a population is scored, an agent missing Quality is credited
    0.75 x the median Quality instead of zero, and coverage says so."""
    from tests.conftest import add_benchmark_result, add_signal, make_agent  # type: ignore

    aids = []
    for i in range(6):
        aid = await make_agent(session, slug=f"rated-{i}")
        aids.append(aid)
        await add_signal(session, aid, "github_stars", 1_000.0 * (i + 1))
        for b in ("bench-a", "bench-b", "bench-c"):
            await add_benchmark_result(session, aid, b, 40.0 + 10 * i)
    unrated = await make_agent(session, slug="no-benchmarks")
    await add_signal(session, unrated, "github_stars", 3_000.0)
    await session.commit()

    # First pass writes the population's pillars; medians come from them.
    await recompute_agents(session, [*aids, unrated], redis_client, settings_with_db)
    pop = await population_stats(session)
    medians = pop.pillar_medians["application"]
    assert "quality" in medians and "adoption" in medians

    p = await compute_for_agent(session, unrated, pop, settings_with_db)
    assert p.quality is None and p.adoption is not None
    expected_fill = settings_with_db.missing_pillar_factor * medians["quality"]
    assert p.inputs["imputed"]["quality"] == pytest.approx(expected_fill)
    assert p.coverage is not None and p.coverage < 1.0
    from scoring.compute import pillar_weights

    weights = pillar_weights("application", settings_with_db)
    flat = sum(w * (getattr(p, k) or 0.0) for k, w in weights.items())
    assert p.agent_score == pytest.approx(flat + weights["quality"] * expected_fill)


# ---------------------------------------------------------- efficiency


async def test_efficiency_is_value_against_the_frontier(
    session, settings_with_db, redis_client
):
    """Efficiency compares price with the cheapest model of equal-or-
    better Quality: the best model isn't punished for costing more than
    weak ones, and a model priced 10x an equally good one scores ~50."""
    from tests.conftest import add_benchmark_result, add_signal, make_agent  # type: ignore

    plan = {
        # slug: (benchmark score, $/M blended, $ per task or None)
        "frontier": (90.0, 3.0, 1.0),
        "match": (70.0, 0.3, None),
        "pricey": (70.0, 3.0, None),
        "weak": (30.0, 0.01, 0.005),
    }
    ids = {}
    for slug, (bench, price, task) in plan.items():
        aid = await make_agent(session, slug=slug)
        await session.execute(
            text("UPDATE agents SET entity_kind = 'foundation_model' WHERE id = :id"),
            {"id": aid},
        )
        ids[slug] = aid
        for b in ("fm-a", "fm-b", "fm-c"):
            await add_benchmark_result(session, aid, b, bench)
        await add_signal(session, aid, "openrouter_price_blended", price)
        if task is not None:
            await add_signal(session, aid, "aa_cost_per_task", task)
    await session.commit()

    await recompute_agents(session, list(ids.values()), redis_client, settings_with_db)
    pop = await population_stats(session)
    got = {
        slug: await compute_for_agent(session, aid, pop, settings_with_db)
        for slug, aid in ids.items()
    }
    # No speed signal: Efficiency is the value score alone.
    assert got["frontier"].efficiency == pytest.approx(100.0)
    assert got["frontier"].inputs["efficiency"]["value"]["basis"] == "aa_cost_per_task"
    assert got["match"].efficiency == pytest.approx(100.0)
    assert got["pricey"].efficiency == pytest.approx(50.0)
    assert got["pricey"].inputs["efficiency"]["value"]["frontier_price"] == (
        pytest.approx(0.3)
    )
    assert got["weak"].efficiency == pytest.approx(100.0)


async def test_artificial_analysis_index_is_a_full_rating_on_its_own(session, _reset_data):
    """The index combines many tests. A new model that tops it and has
    nothing else yet isn't marked down; topping any other single test is."""
    from scoring.compute import (  # type: ignore
        COMPOSITE_BENCHMARK,
        _agent_benchmark_score,
        _all_agent_benchmark_percentiles,
    )

    from tests.conftest import add_benchmark_result, make_agent  # type: ignore

    old = await make_agent(session, slug="old")
    new = await make_agent(session, slug="new")
    arena_only = await make_agent(session, slug="arena-only")
    for aid, name, score in (
        (old, COMPOSITE_BENCHMARK, 40.0),
        (new, COMPOSITE_BENCHMARK, 65.0),
        (old, "lmarena", 1400.0),
        (arena_only, "lmarena", 1500.0),
    ):
        await add_benchmark_result(session, aid, name, score)
    await session.commit()

    coverage: dict = {}
    q = await _all_agent_benchmark_percentiles(session, coverage=coverage)
    assert q[new] == 100.0
    assert q[old] == 0.0
    assert q[arena_only] == pytest.approx(200 / 3)
    assert (coverage[new], coverage[old], coverage[arena_only]) == (3, 3, 1)
    for aid in (new, old, arena_only):
        assert await _agent_benchmark_score(session, aid) == pytest.approx(q[aid])


async def test_unbenchmarked_model_cannot_buy_value_with_price(
    session, settings_with_db, redis_client
):
    """No benchmarks: compared at the fill and capped at it, so a model
    nobody has measured can't top Efficiency by being cheapest."""
    from tests.conftest import add_benchmark_result, add_signal, make_agent  # type: ignore

    ids = []
    for i, (bench, price) in enumerate(((80.0, 1.0), (60.0, 0.5), (40.0, 0.2))):
        aid = await make_agent(session, slug=f"fm-{i}")
        ids.append(aid)
        for b in ("fm-a", "fm-b", "fm-c"):
            await add_benchmark_result(session, aid, b, bench)
        await add_signal(session, aid, "openrouter_price_blended", price)
    unknown = await make_agent(session, slug="fm-unknown")
    await add_signal(session, unknown, "openrouter_price_blended", 0.001)
    await session.execute(
        text("UPDATE agents SET entity_kind = 'foundation_model'")
    )
    await session.commit()

    await recompute_agents(session, [*ids, unknown], redis_client, settings_with_db)
    pop = await population_stats(session)
    p = await compute_for_agent(session, unknown, pop, settings_with_db)
    fill = settings_with_db.missing_pillar_factor * pop.pillar_medians[
        "foundation_model"
    ]["quality"]
    assert p.quality is None
    assert p.efficiency == pytest.approx(fill)
    assert p.inputs["efficiency"]["capped_by_quality"]["uncapped"] == 100.0


# ------------------------------------------------ traffic and closed source


async def test_nothing_to_measure_replaces_the_old_reading(
    session, settings_with_db, redis_client
):
    """-1 is ingestion's "no issues were opened this month"."""
    from scoring.batch import load_batch
    from scoring.compute import _latest_value
    from scoring.enums import SignalSource

    from tests.conftest import add_signal, make_agent  # type: ignore

    rate = SignalSource.GITHUB_ISSUE_CLOSE_RATE_30D
    quiet = await make_agent(session, slug="quiet")
    busy = await make_agent(session, slug="busy")
    week_old = datetime.now(UTC) - timedelta(days=8)
    for aid in (quiet, busy):
        await add_signal(session, aid, "github_stars", 500)
        await add_signal(session, aid, rate.value, 100, captured_at=week_old)
    await add_signal(session, quiet, rate.value, -1)
    await session.commit()

    for batch in (None, await load_batch(session, [quiet, busy], SignalSource)):
        assert await _latest_value(session, quiet, rate, batch) is None
        assert await _latest_value(session, busy, rate, batch) == 100
    await recompute_agents(session, [quiet, busy], redis_client, settings_with_db)
    rows = (await session.execute(text("SELECT agent_id, quality FROM scores"))).all()
    assert {r.agent_id: r.quality for r in rows} == {quiet: None, busy: pytest.approx(50)}


async def test_old_openrouter_reading_lapses(session, settings_with_db):
    from tests.conftest import add_signal, make_agent  # type: ignore

    aid = await make_agent(session, slug="was-busy")
    await add_signal(session, aid, "github_stars", 1_000.0)
    await add_signal(session, aid, "openrouter_app_tokens_30d", 1e12,
                     captured_at=datetime.now(UTC) - timedelta(days=15))
    await session.commit()
    stale = await compute_for_agent(session, aid, await population_stats(session), settings_with_db)
    assert stale.adoption == pytest.approx(50.0, abs=0.1)

    await add_signal(session, aid, "openrouter_app_tokens_30d", 1e12)
    await session.commit()
    fresh = await compute_for_agent(session, aid, await population_stats(session), settings_with_db)
    assert fresh.adoption is not None and fresh.adoption > 60


async def test_closed_source_unmeasured_quality_counts_as_typical(
    session, settings_with_db, redis_client
):
    from sqlalchemy import text

    from tests.conftest import add_benchmark_result, add_signal, make_agent  # type: ignore

    aids = []
    for i in range(6):
        aid = await make_agent(session, slug=f"open-{i}")
        aids.append(aid)
        await add_signal(session, aid, "github_stars", 1_000.0 * (i + 1))
        for b in ("bench-a", "bench-b", "bench-c"):
            await add_benchmark_result(session, aid, b, 40.0 + 10 * i)
    closed = await make_agent(session, slug="closed")
    await add_signal(session, closed, "npm_weekly", 2_000_000.0)
    await session.execute(
        text("UPDATE agents SET eligibility_reasons = '{\"closed_source\": true}' WHERE id = :i"),
        {"i": closed},
    )
    await session.commit()
    await recompute_agents(session, [*aids, closed], redis_client, settings_with_db)
    pop = await population_stats(session)
    p = await compute_for_agent(session, closed, pop, settings_with_db)
    assert p.quality is None
    assert p.inputs["imputed"]["quality"] == pytest.approx(
        pop.pillar_medians["application"]["quality"]
    )


async def test_bulk_recompute_matches_one_at_a_time(session, settings_with_db, redis_client):
    """The bulk loader must apply the expiry and closed-source rules too."""
    from sqlalchemy import text

    from tests.conftest import add_signal, make_agent  # type: ignore

    aids = [await make_agent(session, slug=f"a-{i}") for i in range(5)]
    for i, aid in enumerate(aids):
        await add_signal(session, aid, "github_stars", 1_000.0 * (i + 1))
        await add_signal(session, aid, "bluesky_mentions_7d", 5.0 * i)
    old = datetime.now(UTC) - timedelta(days=15)
    await add_signal(session, aids[0], "openrouter_app_tokens_30d", 1e13, captured_at=old)
    await add_signal(session, aids[1], "openrouter_app_tokens_30d", 1e13)
    await session.execute(
        text("UPDATE agents SET eligibility_reasons = '{\"closed_source\": true}' WHERE id = :i"),
        {"i": aids[2]},
    )
    await session.commit()
    await recompute_agents(session, aids, redis_client, settings_with_db)

    # Same medians for both routes: the ones the next recompute will use.
    pop = await population_stats(session)
    await session.execute(text("DELETE FROM events"))
    await recompute_agents(session, aids, redis_client, settings_with_db)
    for aid in aids:
        single = await compute_for_agent(session, aid, pop, settings_with_db)
        stored = (
            await session.execute(
                text(
                    "SELECT agent_score, adoption FROM scores WHERE agent_id = :a "
                    "ORDER BY computed_at DESC LIMIT 1"
                ),
                {"a": aid},
            )
        ).one()
        assert float(stored.adoption) == pytest.approx(single.adoption, abs=0.02), aid
        assert float(stored.agent_score) == pytest.approx(single.agent_score, abs=0.02), aid
