"""Promoter tests against a real Postgres with the apps/api schema applied.

We hand-insert candidates into ``discovery_candidates`` (skipping the scouts)
and verify the promoter:

- admits agents and rejects what isn't one
- never confuses two projects that want the same slug
- takes back a rejection when a project now passes
- creates an event row + tags + a unique slug
- is idempotent on retry
"""
from __future__ import annotations

import json
import uuid

import pytest
from discovery import promoter
from discovery.enums import DiscoverySource
from discovery.promoter import run_promoter
from discovery.scouts.base import Candidate, insert_candidates
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_reset_data")]


async def _insert_candidate(session, source: str, source_id: str, payload: dict) -> uuid.UUID:
    cid = uuid.uuid4()
    await session.execute(
        text(
            """
            INSERT INTO discovery_candidates (id, source, source_id, raw_payload)
            VALUES (:id, CAST(:source AS discovery_source), :sid, CAST(:payload AS jsonb))
            """
        ),
        {"id": cid, "source": source, "sid": source_id, "payload": json.dumps(payload)},
    )
    await session.commit()
    return cid


async def test_promoter_admits_strong_candidate(session, settings_with_db):
    cid = await _insert_candidate(
        session,
        "github",
        "anthropics/agent-sdk",
        {
            "name": "agent-sdk",
            "full_name": "anthropics/agent-sdk",
            "description": "An autonomous LLM agent using langchain for tool use.",
            "stargazers_count": 5000,
            "pushed_at": "2099-01-01T00:00:00Z",
            "html_url": "https://github.com/anthropics/agent-sdk",
            "topics": ["ai-agent", "llm-agent"],
        },
    )

    result = await run_promoter(session, settings_with_db)
    assert result["admitted"] >= 1

    # Candidate is now linked to an agent.
    row = (
        await session.execute(
            text(
                "SELECT promoted_to_agent_id FROM discovery_candidates WHERE id = :id"
            ),
            {"id": cid},
        )
    ).first()
    assert row is not None and row[0] is not None
    agent_id = row[0]

    # Agent has admitted status, the discovered_via came from github,
    # and an event was emitted.
    agent = (
        await session.execute(
            text(
                "SELECT slug, eligibility_status, discovered_via, github_repo "
                "FROM agents WHERE id = :id"
            ),
            {"id": agent_id},
        )
    ).first()
    slug, status, via, github = agent
    assert status == "admitted"
    assert via == "github_search"
    assert github == "anthropics/agent-sdk"
    assert slug.startswith("agent-sdk")

    events = (
        await session.execute(
            text(
                "SELECT count(*) FROM events "
                "WHERE kind = 'agent_admitted' AND agent_id = :id"
            ),
            {"id": agent_id},
        )
    ).scalar_one()
    assert events == 1


async def test_promoter_rejects_weak_candidate(session, settings_with_db):
    cid = await _insert_candidate(
        session,
        "github",
        "user/todo-app",
        {
            "name": "todo-app",
            "full_name": "user/todo-app",
            "description": "Simple CRUD app",
            "stargazers_count": 3,
        },
    )
    result = await run_promoter(session, settings_with_db)
    assert result["rejected"] >= 1

    rej = (
        await session.execute(
            text(
                "SELECT rejection_reason FROM discovery_candidates WHERE id = :id"
            ),
            {"id": cid},
        )
    ).scalar_one()
    assert rej is not None


async def test_promoter_is_idempotent(session, settings_with_db):
    """Re-running on the same candidate must not duplicate the agent."""
    payload = {
        "name": "agent-foo",
        "full_name": "x/agent-foo",  # deployable artifact, required to admit
        "description": "Autonomous agent that uses anthropic tool-use to plan steps.",
        "stargazers_count": 200,
        "pushed_at": "2099-01-01T00:00:00Z",
    }
    await _insert_candidate(session, "github", "x/agent-foo", payload)
    await run_promoter(session, settings_with_db)
    # Add another candidate with the same slug-derived name from a different source.
    await _insert_candidate(session, "npm", "agent-foo", payload)
    await run_promoter(session, settings_with_db)

    cnt = (
        await session.execute(
            text("SELECT count(*) FROM agents WHERE slug = 'agent-foo'")
        )
    ).scalar_one()
    assert cnt == 1


def _passed(repo: str, stars: int, **more) -> dict:
    """What discovery.vet stores for a project that should be listed."""
    return {
        "name": repo.split("/")[1], "full_name": repo, "github_repo": repo,
        "description": "An AI agent.", "stargazers_count": stars,
        "listing": {"rules": 1, "kind": "agent", "why": "an ai agent"}, **more,
    }


async def _listings(session) -> dict[str, tuple]:
    rows = await session.execute(
        text("SELECT slug, github_repo, eligibility_status::text FROM agents")
    )
    return {r[0]: (r[1], r[2]) for r in rows}


@pytest.fixture
def github_names(monkeypatch):
    """Where GitHub sends each repo name; unknown names are unchanged."""
    names: dict[str, str] = {}

    async def current(_http, repo: str) -> str:
        return names.get(repo.lower(), repo).lower()

    monkeypatch.setattr(promoter, "current_name", current)
    return names


async def test_two_projects_with_one_name_are_both_listed(session, settings_with_db, github_names):
    await _insert_candidate(session, "github", "amorey/agent-zero", _passed("amorey/agent-zero", 12))
    await run_promoter(session, settings_with_db)
    await _insert_candidate(
        session, "github", "agent0ai/agent-zero", _passed("agent0ai/agent-zero", 17_000)
    )
    await run_promoter(session, settings_with_db)
    assert await _listings(session) == {
        "agent-zero": ("amorey/agent-zero", "admitted"),
        "agent0ai-agent-zero": ("agent0ai/agent-zero", "admitted"),
    }


async def test_a_renamed_project_keeps_its_listing(session, settings_with_db, github_names):
    await _insert_candidate(session, "github", "block/goose", _passed("block/goose", 50))
    await run_promoter(session, settings_with_db)
    github_names["block/goose"] = "aaif-goose/goose"
    await _insert_candidate(session, "github", "aaif-goose/goose", _passed("aaif-goose/goose", 60))
    await run_promoter(session, settings_with_db)
    assert await _listings(session) == {"goose": ("aaif-goose/goose", "admitted")}


async def test_a_listing_stored_with_dot_git_is_the_same_project(
    session, settings_with_db, github_names
):
    await _insert_candidate(session, "github", "a/tool", _passed("a/tool", 50))
    await run_promoter(session, settings_with_db)
    await session.execute(
        text("UPDATE agents SET github_repo = 'a/tool.git', eligibility_status = 'deprecated'")
    )
    await _insert_candidate(session, "npm", "tool-cli", _passed("a/tool", 50))
    out = await run_promoter(session, settings_with_db)
    assert (out["admitted"], out["linked"]) == (0, 1)
    assert await _listings(session) == {"tool": ("a/tool.git", "admitted")}


async def test_a_rejected_project_is_listed_once_it_passes(session, settings_with_db):
    # Turned away in the past on a name alone.
    await _insert_candidate(
        session, "github", "OpenHands/OpenHands", {"full_name": "OpenHands/openhands-x"}
    )
    assert (await run_promoter(session, settings_with_db))["rejected"] == 1
    # Seen again without passing: still rejected.
    seen = Candidate(DiscoverySource.GITHUB, "OpenHands/OpenHands", {"full_name": "x/y"})
    await insert_candidates(session, [seen])
    assert (await run_promoter(session, settings_with_db))["candidates_seen"] == 0

    now = Candidate(
        DiscoverySource.GITHUB, "OpenHands/OpenHands", _passed("OpenHands/OpenHands", 96_000)
    )
    await insert_candidates(session, [now])
    assert (await run_promoter(session, settings_with_db))["admitted"] == 1
    assert "openhands" in await _listings(session)


async def test_popular_projects_go_first_when_there_are_too_many(session, settings_with_db):
    for name, stars in (("a/small", 20), ("b/huge", 90_000), ("c/mid", 500)):
        await _insert_candidate(session, "github", name, _passed(name, stars))
    settings = settings_with_db.model_copy(update={"max_admissions_per_update": 2})
    await run_promoter(session, settings)
    assert set(await _listings(session)) == {"huge", "mid"}
    await run_promoter(session, settings)
    assert set(await _listings(session)) == {"huge", "mid", "small"}
