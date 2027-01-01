"""The working shown on the site has to add up to the score."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from scoring.breakdown import KEY, store_breakdowns
from scoring.compute import recompute_agents
from sqlalchemy import text

from .conftest import add_signal, make_agent


def _total(pillar: dict) -> float:
    return sum(m["score"] * m["share"] for m in pillar["metrics"])


@pytest.mark.usefixtures("_reset_data")
async def test_shares_times_scores_give_each_pillar(session, settings_with_db, redis_client):
    app = await make_agent(session, slug="app")
    model = await make_agent(session, slug="model")
    await session.execute(
        text("UPDATE agents SET entity_kind = 'foundation_model' WHERE id = :i"), {"i": model}
    )
    for source, value in (
        ("github_stars", 5000), ("pypi_monthly", 90_000), ("npm_weekly", 400),
        ("github_mentions_7d", 12), ("github_forks", 300), ("github_contributors", 9),
        ("github_first_response_hours_30d", 5), ("github_issue_close_rate_30d", 80),
    ):
        await add_signal(session, app, source, value)
    for source, value in (
        ("bluesky_mentions_7d", 193), ("hn_mentions_7d", 7), ("github_repos_using_model", 14_136),
        ("openrouter_token_volume_30d", 2), ("lmarena_votes", 15_203),
        ("openrouter_price_blended", 1.1), ("output_tokens_per_second", 197),
    ):
        await add_signal(session, model, source, value)
    await add_signal(
        session, model, "bluesky_mentions_7d", 28, captured_at=datetime.now(UTC) - timedelta(days=8)
    )
    bench = uuid.uuid4()
    await session.execute(
        text("INSERT INTO benchmarks (id, name, max_score) VALUES (:i, 'aa-intelligence-index', 100)"),
        {"i": bench},
    )
    await session.execute(
        text("INSERT INTO benchmark_results (agent_id, benchmark_id, captured_at, score) "
             "VALUES (:a, :b, now(), 51)"), {"a": model, "b": bench},
    )
    await session.commit()
    await recompute_agents(session, [app, model], redis_client, settings_with_db)

    stored = {k: json.loads(v) for k, v in redis_client.hashes[KEY].items()}
    rows = (await session.execute(text("SELECT * FROM scores"))).mappings().all()
    assert len(rows) == 2
    for row in rows:
        shown = stored[str(row["agent_id"])]
        for pillar in ("adoption", "quality", "momentum", "community", "efficiency"):
            if row[pillar] is None:
                assert pillar not in shown
            else:
                assert _total(shown[pillar]) == pytest.approx(float(row[pillar]), abs=0.05), pillar

    got = stored[str(model)]
    growth = {m["source"]: m for m in got["momentum"]["metrics"]}
    assert growth["bluesky_mentions_7d"]["before"] == 28
    assert growth["bluesky_mentions_7d"]["score"] == 100
    assert growth["hn_mentions_7d"]["before"] is None  # first measured this week: 60
    # Two tokens would only lower it, so traffic is shown but doesn't count.
    use = {m["source"]: m["share"] for m in got["adoption"]["metrics"]}
    assert use["openrouter_token_volume_30d"] == 0
    assert {m["source"]: m["share"] for m in got["efficiency"]["metrics"]} == {
        "openrouter_price_blended": 0.7, "output_tokens_per_second": 0.3,
    }


async def test_a_redis_fault_does_not_fail_the_scores():
    class Down:
        async def hset(self, *_a, **_k):
            raise ConnectionError

    await store_breakdowns(Down(), {uuid.uuid4(): {}})
