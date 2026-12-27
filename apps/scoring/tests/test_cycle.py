from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from scoring import cycle
from sqlalchemy import event, text

from tests.conftest import add_signal, make_agent  # type: ignore


class StageRedis:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.data: dict[str, str] = {}

    async def get(self, k):
        return self.data.get(k)

    async def set(self, k, v):
        self.data[k] = v

    def pipeline(self, transaction=True):
        return self.inner.pipeline(transaction)


def test_rebalance_time_is_the_last_monday_at_three():
    assert cycle.last_rebalance_time(datetime(2027, 1, 6, 12, tzinfo=UTC)) == datetime(
        2027, 1, 4, 3, tzinfo=UTC
    )
    assert cycle.last_rebalance_time(datetime(2027, 1, 4, 2, tzinfo=UTC)) == datetime(
        2026, 12, 28, 3, tzinfo=UTC
    )


@pytest.mark.asyncio
async def test_cycle_scores_snapshots_and_hands_over(session, settings_with_db, redis_client):
    aid = await make_agent(session, slug="cycle-agent")
    await add_signal(session, aid, "github_stars", 5000)
    await session.commit()
    r = StageRedis(redis_client)
    now = datetime(2027, 1, 6, 12, tzinfo=UTC)
    await cycle.run_cycle(r, now)

    assert r.data["cycle:scored"]
    assert r.data["cycle:tidied"] == "2027-01-06"
    scored = await session.execute(text("SELECT agent_score FROM current_scores"))
    assert scored.scalar_one() is not None
    snapshots = await session.execute(text("SELECT count(*) FROM index_snapshots"))
    assert snapshots.scalar_one() > 0


@pytest.mark.asyncio
async def test_scoring_costs_the_same_queries_for_any_number_of_agents(
    session, engine, settings_with_db, redis_client
):
    """The bill in December 2026 came from asking per agent. Never again."""
    from scoring.compute import recompute_agents

    aids = []
    for i in range(40):
        aid = await make_agent(session, slug=f"n-{i:02d}")
        await add_signal(session, aid, "github_stars", 10.0 * (i + 1))
        await add_signal(
            session, aid, "github_stars", 5.0 * (i + 1),
            captured_at=datetime.now(UTC) - timedelta(days=8),
        )
        aids.append(aid)
    await session.commit()
    counts: list[int] = []
    for batch in (aids[:2], aids[2:]):
        seen: list[str] = []

        def count(_c, _cur, statement, *_rest, seen=seen) -> None:
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", count)
        await recompute_agents(session, batch, redis_client, settings_with_db)
        event.remove(engine.sync_engine, "before_cursor_execute", count)
        counts.append(len(seen))
    assert counts[0] == counts[1] <= 12


@pytest.mark.asyncio
async def test_current_score_always_moves_and_history_hourly(
    session, settings_with_db, redis_client
):
    from scoring.compute import recompute_agents

    aid = await make_agent(session, slug="hourly")

    async def rescore(stars: float) -> tuple[float, list[float]]:
        await add_signal(session, aid, "github_stars", stars)
        await session.commit()
        await recompute_agents(session, [aid], redis_client, settings_with_db)
        now = await session.execute(
            text("SELECT agent_score FROM current_scores WHERE agent_id = :a"), {"a": aid}
        )
        past = await session.execute(
            text("SELECT agent_score FROM scores WHERE agent_id = :a ORDER BY computed_at"),
            {"a": aid},
        )
        return float(now.scalar_one()), [float(r[0]) for r in past]

    first, history = await rescore(100)
    assert history == [first]
    second, history = await rescore(50_000)
    assert second != first
    assert history == [first]
    # An hour on, with nothing new, the change reaches the history.
    await session.execute(
        text("UPDATE latest_scores SET recorded_at = recorded_at - interval '1 hour'")
    )
    third, history = await rescore(50_000)
    assert history[0] == first
    assert history[1:] == [pytest.approx(third)]
    _, history = await rescore(50_000)
    assert len(history) == 2
