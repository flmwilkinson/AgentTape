"""Between the scouts and the database: look up, judge, keep what belongs.

Only projects that should be listed go on to the database. The rest are
remembered in Redis, for as long as the answer is likely to hold, so that
seeing them again costs nothing:

  vetted:<repo>    judged already, under these rules and hand-checked answers
  review:projects  popular, about agents, and unclear; a person decides
                   (``python -m discovery.review``)
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from typing import Any

import httpx

from discovery import details
from discovery.config import Settings
from discovery.listing import RULES, Judgement, judge, known_projects
from discovery.scouts.base import Candidate

log = logging.getLogger(__name__)

REVIEW = "review:projects"
REVIEW_MIN_STARS = 10_000
DAY = 24 * 60 * 60
# How long an answer holds. Projects gain users quickly and rewrite what
# they say about themselves slowly.
KEEP = {"list": 30 * DAY, "early": DAY, "unclear": 14 * DAY, "no": 30 * DAY}

_ABOUT_AGENTS = re.compile(r"agent|assistant|copilot|claw|智能体|助手", re.IGNORECASE)


def repo_of(payload: dict[str, Any]) -> str | None:
    repo = payload.get("github_repo") or payload.get("full_name")
    return str(repo).removesuffix(".git") if repo and "/" in str(repo) else None


async def vet(
    redis_client: Any, http: httpx.AsyncClient, settings: Settings, found: Sequence[Candidate]
) -> list[Candidate]:
    """The candidates to list, with full details and the reason on each.

    If GitHub can't be reached nothing is decided or remembered, and the
    same projects are looked at when they are next seen.
    """
    fresh: dict[str, Candidate] = {}
    keep: list[Candidate] = []
    for c in found:
        if c.raw_payload.get("entity_kind") == "foundation_model":
            keep.append(c)
            continue
        repo = repo_of(c.raw_payload)
        # Without a repository there is nothing to check a claim against.
        # Closed products are added by hand (scripts/seed_closed_source).
        if repo and repo.lower() not in fresh:
            fresh[repo.lower()] = c
    if not fresh:
        return keep
    names = list(fresh)
    seen = await redis_client.mget([f"vetted:{r}" for r in names])
    names = [r for r, was in zip(names, seen, strict=True) if was != _stamp(r)]

    payloads = {r: dict(fresh[r].raw_payload) for r in names}
    if settings.github_token:
        try:
            thin = [r for r in names if payloads[r].get("stargazers_count") is None]
            await _fill(http, settings, payloads, thin, readme=False)
            unsure = [r for r in payloads if judge(payloads[r]).verdict == "unclear"]
            await _fill(http, settings, payloads, unsure, readme=True)
        except details.GithubLookupError as e:
            log.warning("%s; %d projects left for next time", e, len(names))
            return keep

    for r, p in payloads.items():
        j = judge(p)
        full_name = str(p.get("full_name") or r)
        if j.verdict == "list":
            p.pop("readme_agent_count", None)
            # The readme did its job; the database doesn't need it.
            opening = p.pop("readme", None)
            if not p.get("description") and opening:
                p["description"] = opening.split("\n")[0][:280]
            p["listing"] = {"rules": RULES, "kind": j.kind, "why": j.why}
            keep.append(Candidate(fresh[r].source, fresh[r].source_id, p))
            await redis_client.hdel(REVIEW, full_name)
        elif worth_a_look(j, p):
            await redis_client.hset(
                REVIEW,
                mapping={
                    full_name: json.dumps(
                        {"stars": p.get("stargazers_count"), "description": p.get("description")}
                    )
                },
            )
        for name in {r, full_name.lower()}:
            await redis_client.set(f"vetted:{name}", _stamp(name), ex=KEEP[j.verdict])
    return keep


def _stamp(repo: str) -> str:
    """Changes with the rules or this repo's hand-checked answer, so that
    either one makes the project worth judging again."""
    known = known_projects().get(repo, {})
    return ":".join([str(RULES), *known.values()])


def worth_a_look(j: Judgement, p: dict[str, Any]) -> bool:
    """Popular, unclear, and apparently something to do with agents."""
    if j.verdict != "unclear" or (p.get("stargazers_count") or 0) < REVIEW_MIN_STARS:
        return False
    text = " ".join([str(p.get("full_name")), str(p.get("description")), *(p.get("topics") or [])])
    return bool(_ABOUT_AGENTS.search(text)) or (p.get("readme_agent_count") or 0) >= 5


async def _fill(
    http: httpx.AsyncClient,
    settings: Settings,
    payloads: dict[str, dict[str, Any]],
    repos: Sequence[str],
    *,
    readme: bool,
) -> None:
    """Merge GitHub's details over what the scout knew."""
    if not repos:
        return
    for r, d in (await details.fetch(http, settings, repos, readme=readme)).items():
        if d is None:
            payloads.pop(r, None)  # deleted or private
        else:
            payloads[r].update(d)
            payloads[r]["github_repo"] = d["full_name"]
