"""Package ownership and the clean-up built on it."""
from __future__ import annotations

import httpx
import pytest
from discovery.package_owner import github_repos_in, package_belongs_to
from discovery.promoter import repo_slugs, run_promoter
from scripts.clean_listings import clean_packages, retire_duplicates
from sqlalchemy import text

NPM = {
    "juice": {"repository": {"url": "git+https://github.com/Automattic/juice.git"}},
    "mine": {"repository": "me/mine"},
    "sibling": {"homepage": "https://github.com/me/monorepo#readme"},
    "renamed": {"repository": {"url": "https://github.com/old-owner/tool"}},
    "silent": {},
}
REDIRECTS = {"/old-owner/tool": "/new-owner/tool"}


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.url.host == "registry.npmjs.org":
        name = path.removeprefix("/").removesuffix("/latest")
        if name == "down":
            return httpx.Response(503)
        return httpx.Response(200, json=NPM[name]) if name in NPM else httpx.Response(404)
    if path == "/pypi/readme-only/json":
        readme = "Built on https://github.com/big/lib. Source: https://github.com/me/mine"
        return httpx.Response(200, json={"info": {"description": readme}})
    if request.url.host == "pypi.org":
        return httpx.Response(
            200, json={"info": {"project_urls": {"Source": "https://github.com/Me/Mine"}}}
        )
    if path.startswith("/gone/"):
        return httpx.Response(404)
    if path in REDIRECTS:
        return httpx.Response(301, headers={"location": REDIRECTS[path]})
    return httpx.Response(200)


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(_handler))


def test_github_repos_in_reads_the_usual_url_forms():
    assert github_repos_in(
        "git+https://github.com/A/b.git git@github.com:c/d.git https://github.com/e/f.js/issues"
    ) == {"a/b", "c/d", "e/f.js"}


@pytest.mark.parametrize(
    ("eco", "package", "repo", "expected"),
    [
        ("npm", "juice", "alvinunreal/juice", False),  # someone else's package
        ("npm", "juice", "automattic/JUICE", True),
        ("npm", "mine", "me/mine", True),  # "owner/name" shorthand
        ("npm", "sibling", "me/mine", True),  # same owner
        ("npm", "renamed", "new-owner/tool", True),  # GitHub redirects the old name
        ("npm", "silent", "me/mine", False),  # names no repo
        ("npm", "unpublished", "me/mine", False),
        ("npm", "down", "me/mine", None),
        ("pypi", "mine", "me/mine", True),
        ("pypi", "readme-only", "me/mine", True),
        ("pypi", "readme-only", "big/other", False),
        ("npm", "juice", "gone/juice", False),  # repo deleted since
    ],
)
async def test_package_belongs_to(eco, package, repo, expected):
    async with _http() as http:
        assert await package_belongs_to(http, eco, package, repo) is expected


def test_repo_slugs():
    assert repo_slugs("anthropics/claude-code") == {"claude-code", "anthropics-claude-code"}


async def _agent(session, slug: str, repo: str, packages: str, score: float) -> str:
    agent_id = (
        await session.execute(
            text(
                """
                INSERT INTO agents (id, slug, name, description, entity_kind, github_repo,
                                    package_names, discovered_via, eligibility_status)
                VALUES (gen_random_uuid(), :slug, :slug, 'd', 'application', :repo,
                        CAST(:p AS jsonb), 'github_search', 'admitted')
                RETURNING id
                """
            ),
            {"slug": slug, "repo": repo, "p": packages},
        )
    ).scalar_one()
    await session.execute(
        text(
            "INSERT INTO scores (id, agent_id, agent_score, manipulation_resistance, computed_at) "
            "VALUES (gen_random_uuid(), :id, :s, 1, now())"
        ),
        {"id": agent_id, "s": score},
    )
    await session.execute(
        text(
            "INSERT INTO signals (id, agent_id, source, value, captured_at) "
            "VALUES (gen_random_uuid(), :id, 'npm_weekly', 5000000, now()), "
            "(gen_random_uuid(), :id, 'github_stars', 10, now())"
        ),
        {"id": agent_id},
    )
    return agent_id


async def test_clean_packages_drops_only_unowned(session):
    bad = await _agent(session, "juice", "alvinunreal/juice", '{"npm": "juice"}', 70)
    good = await _agent(session, "mine", "me/mine", '{"npm": "mine"}', 50)
    seeded = await _agent(session, "seeded", "me/seeded", '{"npm": "silent"}', 50)
    down = await _agent(session, "down", "me/down", '{"npm": "down"}', 50)

    async with _http() as http:
        await clean_packages(session, http, {"seeded": {"npm": "silent"}})

    async def state(agent_id):
        names = (
            await session.execute(
                text("SELECT package_names FROM agents WHERE id = :id"), {"id": agent_id}
            )
        ).scalar_one()
        sources = (
            await session.execute(
                text("SELECT source::text FROM signals WHERE agent_id = :id ORDER BY 1"),
                {"id": agent_id},
            )
        ).scalars()
        return names, list(sources)

    assert await state(bad) == ({}, ["github_stars"])
    for kept in (good, seeded, down):
        names, sources = await state(kept)
        assert names and sources == ["github_stars", "npm_weekly"]


async def test_retire_duplicates_keeps_the_higher_scored_row(session):
    await _agent(session, "tool", "acme/tool", "{}", 60)
    await _agent(session, "acme-tool", "Acme/Tool", "{}", 40)
    await _agent(session, "tool-extra", "acme/tool", "{}", 30)  # other package, same repo

    await retire_duplicates(session)

    rows = await session.execute(
        text("SELECT slug, eligibility_status::text FROM agents WHERE slug LIKE '%tool%'")
    )
    assert dict(rows.all()) == {
        "tool": "admitted",
        "acme-tool": "deprecated",
        "tool-extra": "admitted",
    }


async def test_promoter_links_a_listed_repo_instead_of_adding_it(session, settings_with_db):
    listed = await _agent(session, "gizmo", "acme/gizmo", "{}", 50)
    cid = (
        await session.execute(
            text(
                """
                INSERT INTO discovery_candidates (id, source, source_id, raw_payload)
                VALUES (gen_random_uuid(), 'npm', 'acme/gizmo', CAST(:p AS jsonb)) RETURNING id
                """
            ),
            {
                "p": """{"name": "acme/gizmo", "github_repo": "Acme/gizmo",
                "description": "An autonomous LLM agent using langchain for tool use.",
                "stargazers_count": 5000, "pushed_at": "2099-01-01T00:00:00Z",
                "topics": ["ai-agent", "llm-agent"]}"""
            },
        )
    ).scalar_one()
    await session.commit()
    await run_promoter(session, settings_with_db)

    linked = await session.execute(
        text("SELECT promoted_to_agent_id FROM discovery_candidates WHERE id = :id"), {"id": cid}
    )
    assert linked.scalar_one() == listed
    n = await session.execute(
        text("SELECT count(*) FROM agents WHERE lower(github_repo) = 'acme/gizmo'")
    )
    assert n.scalar_one() == 1
