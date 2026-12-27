"""Full details for GitHub projects, fetched before anything is judged.

A project can reach us as little more than a name: a Hacker News link, a
code-search hit, an npm package. Judged on that alone, well-known agents
were turned away. One GraphQL request covers 50 projects, and the readme
says what a one-line description often doesn't.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from typing import Any

import httpx

from discovery.config import Settings

log = logging.getLogger(__name__)

GRAPHQL = "https://api.github.com/graphql"
BATCH = 50
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")

FIELDS = """
  nameWithOwner name description homepageUrl stargazerCount forkCount
  isArchived isDisabled isFork pushedAt createdAt
  primaryLanguage { name } licenseInfo { spdxId }
  repositoryTopics(first: 20) { nodes { topic { name } } }
"""
README = """
  readme: object(expression: "HEAD:README.md") { ... on Blob { text } }
  readmeLower: object(expression: "HEAD:readme.md") { ... on Blob { text } }
"""


class GithubLookupError(Exception):
    """GitHub didn't answer. Nothing should be decided from this."""


async def fetch(
    http: httpx.AsyncClient, settings: Settings, repos: Sequence[str], *, readme: bool = False
) -> dict[str, dict[str, Any] | None]:
    """Lower-cased repo -> details in the shape of a search result.

    A repo GitHub says doesn't exist maps to None. Renamed repos answer
    under their new name in ``full_name``.
    """
    names = sorted({r.lower() for r in repos if _REPO.fullmatch(r)})
    out: dict[str, dict[str, Any] | None] = {}
    for i in range(0, len(names), BATCH):
        part = names[i : i + BATCH]
        query = "query {" + "".join(
            f'r{n}: repository(owner: "{r.split("/")[0]}", name: "{r.split("/")[1]}")'
            f" {{ {FIELDS} {README if readme else ''} }}\n"
            for n, r in enumerate(part)
        ) + "}"
        data = await _post(http, settings, query)
        for n, r in enumerate(part):
            node = data.get(f"r{n}")
            out[r] = _as_payload(node) if node else None
    return out


async def _post(http: httpx.AsyncClient, settings: Settings, query: str) -> dict[str, Any]:
    for attempt in range(3):
        try:
            r = await http.post(
                GRAPHQL,
                json={"query": query},
                headers={"Authorization": f"Bearer {settings.github_token}"},
                timeout=60.0,
            )
            body = r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError) as e:
            log.info("github details: %s", e)
            body = {}
        errors = body.get("errors") or []
        # A missing repo is reported as an error beside the others' data.
        if isinstance(body.get("data"), dict) and all(e.get("type") == "NOT_FOUND" for e in errors):
            data: dict[str, Any] = body["data"]
            return data
        await asyncio.sleep(2 * (attempt + 1))
    raise GithubLookupError("github details unavailable")


def _as_payload(n: dict[str, Any]) -> dict[str, Any]:
    topics = [t["topic"]["name"] for t in (n.get("repositoryTopics") or {}).get("nodes") or []]
    out = {
        "name": n["name"],
        "full_name": n["nameWithOwner"],
        "description": n.get("description"),
        "html_url": f"https://github.com/{n['nameWithOwner']}",
        "homepage": n.get("homepageUrl"),
        "stargazers_count": n.get("stargazerCount"),
        "forks_count": n.get("forkCount"),
        "topics": topics,
        "language": (n.get("primaryLanguage") or {}).get("name"),
        "license": (n.get("licenseInfo") or {}).get("spdxId"),
        "pushed_at": n.get("pushedAt"),
        "created_at": n.get("createdAt"),
        "archived": bool(n.get("isArchived")),
        "disabled": bool(n.get("isDisabled")),
        "fork": bool(n.get("isFork")),
    }
    if "readme" in n:
        text = ((n.get("readme") or n.get("readmeLower")) or {}).get("text") or ""
        out["readme"] = opening(text)
        out["readme_agent_count"] = len(re.findall(r"\bagents?\b", text, re.I))
    return out


_NOISE = re.compile(
    r"<!--.*?-->|<(style|script|table|details)\b.*?</\1>|```.*?```", re.DOTALL | re.IGNORECASE
)


def opening(markdown: str, limit: int = 600) -> str:
    """The first sentences of a readme, without badges, headings or HTML."""
    text = _NOISE.sub(" ", markdown[:20_000])
    text = re.sub(r"<[^>]+>", "\n", text)
    text = re.sub(r"!\[[^\]]*\](\([^)]*\)|\[[^\]]*\])", " ", text)  # images
    text = re.sub(r"\[([^\]]*)\](\([^)]*\)|\[[^\]]*\])", r"\1", text)  # links
    kept: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        if re.match(r"[\s>]*\[!\w+\]", block):  # a "TIP" or "NOTE" box
            continue
        lines = [
            x.strip().lstrip(">").strip()
            for x in block.splitlines()
            if not re.match(r"\s*([#|=]|[-*+] |\d+\. |\[\w[^\]]*\]:|-{3,}|:{3})", x)
        ]
        para = re.sub(r"[*_`]{1,3}", "", " ".join(x for x in lines if x)).strip()
        # Navigation rows and language pickers have no sentence in them.
        if len(re.findall(r"[a-z]{2,}", para, re.I)) < 5 and not re.search(r"[\u4e00-\u9fff]{8}", para):
            continue
        if para.count("|") + para.count("•") + para.count("·") >= 3:
            continue
        kept.append(para)
        if sum(map(len, kept)) >= limit:
            break
    return "\n".join(kept)[:limit]
