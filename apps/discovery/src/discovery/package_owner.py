"""Does an npm or PyPI package belong to a given GitHub repo?

A repo's package.json / pyproject.toml names a package, but the name may
never have been published by that project, or may belong to someone else.
Trusting it credited a small agent called "juice" with the 5.6M weekly
downloads of npm's unrelated ``juice`` (a CSS inliner) and put it at #2
in the agent ranking. So ask the registry which GitHub repo the package
comes from.
"""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

log = logging.getLogger(__name__)

_GITHUB_REPO = re.compile(
    r"github\.com[/:]([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+)", re.IGNORECASE
)


def github_repos_in(text: str) -> set[str]:
    """Lower-cased ``owner/name`` for every GitHub repo linked in ``text``."""
    return {
        f"{owner}/{re.sub(r'(\.git)?[.]*$', '', name)}".lower()
        for owner, name in _GITHUB_REPO.findall(text)
    }


def _npm_links(data: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("repository", "homepage", "bugs"):
        v = data.get(key)
        if isinstance(v, dict):
            v = v.get("url")
        if isinstance(v, str):
            # npm shorthand: "owner/name" or "github:owner/name".
            m = re.fullmatch(r"(?:github:)?([\w-]+/[\w.-]+)", v)
            parts.append(f"github.com/{m.group(1)}" if m else v)
    return " ".join(parts)


def _pypi_links(data: dict[str, Any]) -> str:
    info = data.get("info") or {}
    urls = list((info.get("project_urls") or {}).values())
    return " ".join(str(u) for u in [*urls, info.get("home_page")] if u)


async def _current_name(http: httpx.AsyncClient, repo: str) -> str | None:
    """Where GitHub sends ``repo`` today; renamed repos redirect.

    A deleted repo has no other name, so it keeps its own. None means
    GitHub didn't answer.
    """
    try:
        r = await http.head(f"https://github.com/{repo}", follow_redirects=True)
    except httpx.HTTPError:
        return None
    if r.status_code == 404:
        return repo.lower()
    if r.status_code != 200:
        return None
    return r.url.path.strip("/").lower()


async def package_belongs_to(
    http: httpx.AsyncClient, ecosystem: str, package: str, repo: str
) -> bool | None:
    """True / False, or None when the registry or GitHub didn't answer.

    A package that isn't published, or that names no GitHub repo, is
    False: without proof the downloads aren't credited. The hand-checked
    seed_package_names.json covers real exceptions.
    """
    if ecosystem == "npm":
        url = f"https://registry.npmjs.org/{quote(package, safe='@')}/latest"
        links = _npm_links
    elif ecosystem == "pypi":
        url = f"https://pypi.org/pypi/{quote(package, safe='')}/json"
        links = _pypi_links
    else:
        return None
    try:
        r = await http.get(url, follow_redirects=True)
        if r.status_code == 404:
            return False
        if r.status_code != 200:
            return None
        data = r.json() or {}
        linked = github_repos_in(links(data))
        # Some projects link their repo only from the PyPI readme. Those
        # also link other people's repos, so only this exact one counts.
        readme = str((data.get("info") or {}).get("description") or "")
        if repo.lower() in github_repos_in(readme):
            return True
    except (httpx.HTTPError, ValueError) as e:
        log.debug("ownership check failed for %s:%s: %s", ecosystem, package, e)
        return None
    if not linked:
        return False

    want = repo.lower()
    # Same owner is enough: monorepos publish from a sibling repo.
    if any(x.split("/")[0] == want.split("/")[0] for x in linked):
        return True
    # Either side may use a name from before a rename or transfer.
    now = await _current_name(http, repo)
    unanswered = now is None
    for x in linked:
        other = await _current_name(http, x)
        if other is None:
            unanswered = True
        elif other == now:
            return True
    return None if unanswered else False
