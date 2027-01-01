"""Scraped benchmark rows go; Artificial Analysis's rows stay."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from scripts.clean_benchmarks import delete_scraped
from sqlalchemy import text

pytestmark = pytest.mark.asyncio

AA_RUN = datetime(2026, 9, 24, 2, 30, tzinfo=UTC)
SCRAPE = datetime(2026, 12, 13, 2, 31, tzinfo=UTC)


async def test_only_scraped_rows_are_deleted(session):
    aid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO agents (id, slug, name, entity_kind, discovered_via, eligibility_status) "
            "VALUES (:id, 'm', 'm', 'foundation_model', 'github_search', 'admitted')"
        ),
        {"id": aid},
    )
    for name, at, score in (
        ("gpqa-diamond", AA_RUN, 91.0),
        ("hle", AA_RUN, 44.0),
        ("gpqa-diamond", SCRAPE, 40.0),
        ("mmmu", SCRAPE, 125.0),
        ("swe-bench-verified", SCRAPE, 70.0),
    ):
        await session.execute(
            text(
                "INSERT INTO benchmarks (id, name) VALUES (gen_random_uuid(), :n) "
                "ON CONFLICT (name) DO NOTHING"
            ),
            {"n": name},
        )
        await session.execute(
            text(
                "INSERT INTO benchmark_results (agent_id, benchmark_id, captured_at, score) "
                "SELECT :a, id, :t, :s FROM benchmarks WHERE name = :n"
            ),
            {"a": aid, "t": at, "s": score, "n": name},
        )
    assert len(await delete_scraped(session)) == 2
    left = await session.execute(
        text(
            "SELECT b.name, r.score::float FROM benchmark_results r "
            "JOIN benchmarks b ON b.id = r.benchmark_id ORDER BY b.name"
        )
    )
    assert [tuple(r) for r in left] == [
        ("gpqa-diamond", 91.0), ("hle", 44.0), ("swe-bench-verified", 70.0),
    ]
    await session.rollback()
