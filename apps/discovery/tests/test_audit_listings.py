"""The one-off check of listings from before the rules."""
from __future__ import annotations

import pytest
from scripts.audit_listings import audit
from sqlalchemy import text

from tests.test_vet import SETTINGS, Github, _node

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_reset_data")]


async def _add(session, slug, repo, via="github_search", desc="d", models=None):
    await session.execute(
        text(
            "INSERT INTO agents (id, slug, name, description, entity_kind, github_repo, "
            "hf_model_ids, discovered_via, eligibility_status) VALUES (gen_random_uuid(), :s, :s, "
            ":d, 'application', :r, :m, CAST(:v AS discovery_via), 'admitted')"
        ),
        {"s": slug, "r": repo, "d": desc, "v": via, "m": models},
    )


async def test_audit_removes_only_what_isnt_an_agent(session):
    await _add(session, "nova", "a/nova.git", desc="nova: discovered AI agent.")
    await _add(session, "lists", "a/lists")
    await _add(session, "gone", "a/gone")
    await _add(session, "small", "a/small")
    await _add(session, "vague", "a/vague")
    await _add(session, "a-model", None, models=["x/a-model-GGUF"])
    await _add(session, "by-hand", "a/lists", via="manual")
    await session.commit()
    gh = Github({
        "a/nova": _node("A/Nova", description="A coding agent"),
        "a/lists": _node("a/lists", description="A curated list of AI agents"),
        "a/small": _node("a/small", description="A coding agent", stargazerCount=2),
        "a/vague": _node("a/vague", description="The lobster way."),
    })
    lines = await audit(session, gh.client(), SETTINGS)
    rows = await session.execute(
        text("SELECT slug, eligibility_status::text, github_repo, description FROM agents")
    )
    got = {r[0]: r[1:] for r in rows}
    assert {s for s, r in got.items() if r[0] == "deprecated"} == {"lists", "gone", "a-model"}
    assert got["nova"] == ("admitted", "A/Nova", "A coding agent")
    assert got["vague"][2] == "d"
    assert any("reading list" in x for x in lines)
