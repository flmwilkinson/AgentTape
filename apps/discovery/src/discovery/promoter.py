"""Promoter: turns waiting candidates into listings.

Whether something belongs is decided in ``discovery.listing``, before it
gets here: ``discovery.vet`` looks up a project's full details and stores
only those that pass, with ``listing`` set on the payload. Anything
without it (rows from before December 2026) is judged here on what was
stored.

Admission:
  - find the project if it is already listed, under this or an old name
  - otherwise pick a slug nobody else has
  - description and tags from the project's own words
  - emit agent_admitted event into the events table + Redis pub/sub
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, cast
from uuid import UUID

import httpx
import redis.asyncio as redis_async
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from discovery.config import Settings, get_settings
from discovery.enrichment import enrich_agent
from discovery.enums import DiscoverySource, DiscoveryVia
from discovery.listing import RULES, judge
from discovery.package_owner import current_name
from discovery.vet import repo_of

log = logging.getLogger(__name__)

SLUG_NONALNUM = re.compile(r"[^a-z0-9]+")
DISCOVERY_VIA_BY_SOURCE: dict[DiscoverySource, DiscoveryVia] = {
    DiscoverySource.GITHUB: DiscoveryVia.GITHUB_SEARCH,
    DiscoverySource.HUGGINGFACE: DiscoveryVia.HF_TRENDING,
    DiscoverySource.MCP_REGISTRY: DiscoveryVia.MCP_REGISTRY,
    DiscoverySource.HACKER_NEWS: DiscoveryVia.HN_SUBMISSION,
    DiscoverySource.NPM: DiscoveryVia.NPM_SEARCH,
    DiscoverySource.PYPI: DiscoveryVia.NPM_SEARCH,  # closest fit in the enum
    DiscoverySource.ARXIV: DiscoveryVia.ARXIV_PAPER,
    DiscoverySource.MANUAL: DiscoveryVia.MANUAL,
}


async def run_promoter(
    session: AsyncSession,
    settings: Settings | None = None,
    *,
    max_seconds: float | None = None,
) -> dict[str, Any]:
    """Decide on waiting candidates. With ``max_seconds`` it stops there
    and leaves the rest waiting for the next run."""
    settings = settings or get_settings()
    redis_client = redis_async.from_url(settings.redis_url, decode_responses=True)

    # Most popular first: a cap on admissions must never hold back the
    # project everyone will look for.
    pending = await session.execute(
        text(
            """
            SELECT id, source, source_id, raw_payload
            FROM discovery_candidates
            WHERE promoted_to_agent_id IS NULL AND rejection_reason IS NULL
            ORDER BY raw_payload->>'entity_kind' = 'foundation_model' DESC NULLS LAST,
                     raw_payload->'listing'->>'closed_source' = 'true' DESC NULLS LAST,
                     CASE WHEN raw_payload->>'stargazers_count' ~ '^[0-9]+$'
                          THEN CAST(raw_payload->>'stargazers_count' AS bigint) END
                     DESC NULLS LAST,
                     found_at ASC
            LIMIT 1000
            """
        ),
    )
    rows = pending.all()

    admitted = linked = rejected = 0
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=10.0) as http:
        for cand_id, source, source_id, payload in rows:
            if max_seconds is not None and time.monotonic() - started >= max_seconds:
                log.info("promoter: out of time, the rest wait for the next run")
                break
            p = payload or {}
            if admitted >= settings.max_admissions_per_update:
                break
            # Foundation models come from OpenRouter's own catalogue, so
            # there is nothing to judge.
            if p.get("entity_kind") == "foundation_model":
                reasons: dict[str, Any] = {"foundation_model_catalogue": True}
            elif p.get("listing"):
                reasons = p["listing"]
                if reasons.get("closed_source") and (
                    holder := await _already_listed(session, p)
                ):
                    await _reject(session, cand_id, {"kind": "listed already", "as": holder})
                    rejected += 1
                    continue
            elif not repo_of(p):
                # Nothing a claim could be checked against, or a user could run.
                await _reject(session, cand_id, {"kind": "no repository"})
                rejected += 1
                continue
            else:
                j = judge(p)
                reasons = {"rules": RULES, "kind": j.kind, "why": j.why}
                if j.verdict != "list":
                    await _reject(session, cand_id, {"verdict": j.verdict, **reasons})
                    rejected += 1
                    continue
            added = await _admit(
                session, redis_client, http, settings, cand_id, source, source_id, p, reasons
            )
            admitted += added
            linked += not added

    await session.commit()
    await redis_client.aclose()
    out = {
        "candidates_seen": len(rows), "admitted": admitted, "linked": linked, "rejected": rejected,
    }
    log.info("promoter: %s", out)
    return out


# ----------------------------------------------------------- admit/reject


async def _already_listed(session: AsyncSession, payload: dict[str, Any]) -> str | None:
    """The listing that has this closed-source product's website or name.

    A name alone isn't proof that it's the same product, but adding a
    second one under it would be worse than waiting for a person.
    """
    found = await session.execute(
        text(
            """
            SELECT slug FROM (
                SELECT slug, regexp_replace(
                           lower(homepage_url), '^https?://(www\\.)?([^/:?#]+).*$', '\\2') AS host
                FROM agents WHERE entity_kind = 'application'
            ) a
            WHERE slug = :slug OR host = :domain OR right(host, length(:domain) + 1) = '.' || :domain
            ORDER BY host = :domain DESC NULLS LAST LIMIT 1
            """
        ),
        {"slug": _make_slug(str(payload.get("name") or "")), "domain": payload.get("domain")},
    )
    return found.scalar_one_or_none()


async def _find_listing(
    session: AsyncSession, http: httpx.AsyncClient, repo: str, slug: str
) -> tuple[UUID | None, str]:
    """(the listing this repo already has, or None; the slug to use).

    A slug used to be enough to call two projects the same, so
    agent0ai/agent-zero was taken for amorey/agent-zero and never listed.
    A listing named after a package isn't matched: packages often name a
    repo they were forked from.
    """
    rows = (
        await session.execute(
            text(
                "SELECT id, slug, regexp_replace(lower(github_repo), '\\.git$', '') AS repo, "
                "eligibility_status::text AS status FROM agents "
                "WHERE slug = :slug OR (lower(github_repo) IN (lower(:repo), lower(:repo) || '.git') "
                "AND entity_kind = 'application' AND slug = ANY(:slugs)) "
                "ORDER BY eligibility_status = 'admitted' DESC"
            ),
            {"repo": repo, "slug": slug, "slugs": list(repo_slugs(repo))},
        )
    ).all()
    for r in rows:
        if r.repo == repo.lower():
            # It passes now, whatever took it down before.
            if r.status != "admitted":
                await session.execute(
                    text(
                        "UPDATE agents SET eligibility_status = "
                        "CAST('admitted' AS eligibility_status) WHERE id = :id"
                    ),
                    {"id": r.id},
                )
            return r.id, r.slug
    if not rows:
        return None, slug
    # Someone else has the slug, unless it's this project under an old name.
    holder = rows[0]
    if holder.repo and await current_name(http, holder.repo) == repo.lower():
        await session.execute(
            text("UPDATE agents SET github_repo = :repo WHERE id = :id"),
            {"repo": repo, "id": holder.id},
        )
        return holder.id, holder.slug
    return None, _make_slug(repo)


async def _admit(
    session: AsyncSession,
    redis_client: Any,
    http: httpx.AsyncClient,
    settings: Settings,
    candidate_id: UUID,
    source: str,
    source_id: str,
    payload: dict[str, Any],
    reasons: dict[str, Any],
) -> bool:
    """List a project. False if it was listed already and is only linked."""
    name = _extract_name(payload, source_id)
    slug = _make_slug(name)
    src_enum = DiscoverySource(source) if isinstance(source, str) else source
    via = DISCOVERY_VIA_BY_SOURCE.get(src_enum, DiscoveryVia.MANUAL)

    # entity_kind is carried through on the payload by scouts that
    # admit non-application stocks (openrouter for foundation_model,
    # eventually mcp registries for mcp_server). Default is application.
    entity_kind = payload.get("entity_kind") or "application"

    github_repo = _extract_github(payload, source_id, src_enum)
    if entity_kind == "application" and github_repo:
        listed, slug = await _find_listing(session, http, github_repo, slug)
        if listed is not None:
            await _link(session, candidate_id, listed)
            return False

    enrichment = await enrich_agent(settings, payload, name)

    # Insert agent. UNIQUE(slug) guarantees idempotency on retries.
    inserted = await session.execute(
        text(
            """
            INSERT INTO agents (
                id, slug, name, description, homepage_url, entity_kind,
                github_repo, hf_org, hf_model_ids, package_names, arxiv_ids,
                discovered_via, eligibility_status,
                eligibility_reasons, last_admitted_check_at
            ) VALUES (
                gen_random_uuid(), :slug, :name, :desc, :homepage, :entity_kind,
                :github, :hforg, :hfmodels, CAST(:packages AS jsonb), :arxiv,
                CAST(:via AS discovery_via),
                CAST('admitted' AS eligibility_status),
                CAST(:reasons AS jsonb), now()
            )
            ON CONFLICT (slug) DO NOTHING
            RETURNING id
            """
        ),
        {
            "slug": slug,
            "name": name,
            "desc": enrichment.description,
            "homepage": _extract_homepage(payload),
            "entity_kind": entity_kind,
            "github": github_repo,
            "hforg": _extract_hf_org(payload, src_enum),
            "hfmodels": _extract_hf_models(payload, src_enum),
            "packages": json.dumps(
                _merge_packages(
                    enrichment.detected_packages,
                    _extract_packages(source_id, src_enum),
                )
            ),
            "arxiv": _extract_arxiv(payload, src_enum),
            "via": via.value,
            "reasons": json.dumps(reasons),
        },
    )
    row = inserted.first()
    if row is None:
        # Slug already taken (admitted via another source). Link the candidate
        # to the existing agent row.
        existing = await session.execute(
            text("SELECT id FROM agents WHERE slug = :slug"), {"slug": slug}
        )
        # SQLAlchemy 2.1 leaves scalar_one() on a text() result as an
        # unresolved TypeVar; the column is the uuid primary key.
        agent_id = cast(UUID, existing.scalar_one())
    else:
        agent_id = row[0]

    # Tags from rule-based enrichment (capability / deployment / etc.).
    for kind, values in enrichment.tags.items():
        for value in values:
            await _attach_tag(session, agent_id, kind, value)

    # Auto-detected model dependency families ("powered by Claude" →
    # model_dep:claude). Manual seed entries override at runtime via
    # the same _attach_tag path; ON CONFLICT DO NOTHING means re-runs
    # are idempotent.
    for family in enrichment.model_dep_families:
        await _attach_tag(
            session,
            agent_id,
            "model_dep",
            family,
            display_name=family.title(),
        )

    await _link(session, candidate_id, agent_id)
    if row is None:
        return False

    # Event row + Redis publish.
    event_payload = {
        "agent_id": str(agent_id),
        "slug": slug,
        "name": name,
        "reasons": reasons,
        "via": via.value,
    }
    await session.execute(
        text(
            """
            INSERT INTO events (id, kind, agent_id, payload)
            VALUES (gen_random_uuid(), CAST('agent_admitted' AS event_kind), :aid, CAST(:p AS jsonb))
            """
        ),
        {"aid": agent_id, "p": json.dumps(event_payload)},
    )
    # Publish to events.global (firehose) and events.agent.<slug> (per-agent
    # channel). Both topology keys are documented in apps/realtime — clients
    # subscribe to whichever scope they need without server-side JSON filtering.
    body = json.dumps({"kind": "agent_admitted", **event_payload})
    try:
        await redis_client.publish("events.global", body)
        await redis_client.publish(f"events.agent.{slug}", body)
    except Exception as e:
        log.warning("redis publish failed: %s", e)
    return True


async def _link(session: AsyncSession, candidate_id: UUID, agent_id: UUID) -> None:
    await session.execute(
        text("UPDATE discovery_candidates SET promoted_to_agent_id = :aid WHERE id = :cid"),
        {"aid": agent_id, "cid": candidate_id},
    )


async def _reject(
    session: AsyncSession, candidate_id: UUID, reasons: dict[str, Any]
) -> None:
    await session.execute(
        text(
            """
            UPDATE discovery_candidates
            SET rejection_reason = :reason
            WHERE id = :id
            """
        ),
        {
            "id": candidate_id,
            "reason": json.dumps(reasons),
        },
    )


async def _attach_tag(
    session: AsyncSession,
    agent_id: UUID,
    kind: str,
    value: str,
    *,
    display_name: str | None = None,
) -> None:
    # Idempotent upsert on tags + agent_tags. display_name defaults to a
    # title-cased version of the value; pass an explicit override when the
    # tag is human-named (e.g. model_dep family chips: "Claude" not "claude").
    display = display_name or value.replace("-", " ").title()
    await session.execute(
        text(
            """
            INSERT INTO tags (id, kind, value, display_name)
            VALUES (gen_random_uuid(), CAST(:kind AS tag_kind), :value, :display)
            ON CONFLICT (kind, value) DO NOTHING
            """
        ),
        {"kind": kind, "value": value, "display": display},
    )
    res = await session.execute(
        text(
            "SELECT id FROM tags WHERE kind = CAST(:kind AS tag_kind) AND value = :value"
        ),
        {"kind": kind, "value": value},
    )
    tag_id = cast(UUID, res.scalar_one())
    await session.execute(
        text(
            """
            INSERT INTO agent_tags (agent_id, tag_id)
            VALUES (:aid, :tid)
            ON CONFLICT DO NOTHING
            """
        ),
        {"aid": agent_id, "tid": tag_id},
    )


# ------------------------------------------------------- payload extractors


def _extract_name(payload: dict[str, Any], source_id: str) -> str:
    # Order matters. Prefer fields the scout set deliberately (name,
    # full_name) over derived ones, then fall back to anything that
    # carries an "owner/repo" form before giving up to source_id.
    # source_id is a last resort because some scouts encode metadata
    # into it (e.g. HN's "<story_id>:<full_name>") which produces
    # ugly slugs like "48068741-owner-repo".
    return (
        payload.get("name")
        or payload.get("full_name")
        or payload.get("github_repo")
        or payload.get("title")
        or source_id
    )


def _extract_homepage(payload: dict[str, Any]) -> str | None:
    return (
        payload.get("homepage")
        or payload.get("html_url")
        or (payload.get("links") or {}).get("homepage")
        or payload.get("home_page")
    )


def _extract_github(
    payload: dict[str, Any], source_id: str, source: DiscoverySource
) -> str | None:
    if source == DiscoverySource.GITHUB:
        return payload.get("full_name") or source_id
    return payload.get("github_repo") or payload.get("full_name")


def _extract_hf_org(payload: dict[str, Any], source: DiscoverySource) -> str | None:
    if source != DiscoverySource.HUGGINGFACE:
        return None
    hf_id = payload.get("id") or ""
    return hf_id.split("/", 1)[0] if "/" in hf_id else None


def _extract_hf_models(
    payload: dict[str, Any], source: DiscoverySource
) -> list[str] | None:
    if source != DiscoverySource.HUGGINGFACE:
        return None
    hf_id = payload.get("id")
    return [hf_id] if hf_id else None


def _extract_packages(source_id: str, source: DiscoverySource) -> dict[str, str]:
    """The package that led us here; its scout uses the name as source_id."""
    if source in (DiscoverySource.NPM, DiscoverySource.PYPI):
        return {source.value: source_id}
    return {}


def _merge_packages(main: dict[str, str], found: dict[str, str]) -> dict[str, str]:
    """The repo's own package first. The one a scout found may be a small
    add-on from the same repo."""
    return {**found, **main}


def _extract_arxiv(
    payload: dict[str, Any], source: DiscoverySource
) -> list[str] | None:
    if source != DiscoverySource.ARXIV:
        return None
    aid = payload.get("arxiv_id")
    return [aid] if aid else None


def repo_slugs(repo: str) -> set[str]:
    """The slugs a repo gets when it is listed under its own name."""
    return {_make_slug(repo), _make_slug(repo.split("/")[-1])}


def _make_slug(name: str) -> str:
    base = SLUG_NONALNUM.sub("-", name.lower()).strip("-")[:100]
    return base or "agent"
