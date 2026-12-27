"""The hand-checked list of closed-source products."""
from __future__ import annotations

import json

import pytest
from scripts.seed_closed_source import SEED_PATH, seed_products
from sqlalchemy import text

PRODUCTS = json.loads(SEED_PATH.read_text(encoding="utf-8"))["products"]


def test_list_is_well_formed():
    slugs = [p["slug"] for p in PRODUCTS]
    assert len(slugs) == len(set(slugs))
    for p in PRODUCTS:
        assert p["homepage_url"].startswith("https://")
        assert len(p["description"]) > 40
        # A phrase must not be one ordinary word.
        assert " " in p["search_phrase"] or "." in p["search_phrase"], p["slug"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_reset_data")
async def test_seeding_twice_adds_once_and_leaves_other_agents_alone(session):
    await session.execute(
        text(
            "INSERT INTO agents (id, slug, name, discovered_via, eligibility_status) "
            "VALUES (gen_random_uuid(), 'manus', 'someone else', 'github_search', 'admitted')"
        )
    )
    first = await seed_products(session, PRODUCTS)
    again = await seed_products(session, PRODUCTS)
    assert sum(n.startswith("ADD") for n in first) == len(PRODUCTS) - 1
    assert not any(n.startswith("ADD") for n in again)
    assert any(n.startswith("SKIP manus") for n in first)

    row = (
        await session.execute(
            text(
                """
                SELECT a.eligibility_reasons->>'closed_source' AS closed, a.package_names,
                       c.raw_payload->>'search_phrase' AS phrase
                FROM agents a JOIN discovery_candidates c ON c.promoted_to_agent_id = a.id
                WHERE a.slug = 'amp'
                """
            )
        )
    ).one()
    assert (row.closed, row.phrase) == ("true", "ampcode.com")
    assert row.package_names == {"npm": "@ampcode/cli"}
    name = await session.execute(text("SELECT name FROM agents WHERE slug = 'manus'"))
    assert name.scalar_one() == "someone else"
