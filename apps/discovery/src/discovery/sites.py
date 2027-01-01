"""Find closed-source agents by reading the homepages of popular websites.

A product with no public code never shows up on GitHub or in a package
registry, but it does have a website. Once a day this looks at:

- websites on AI-style domains (.ai, .dev, ...) among the 200,000 most
  visited in the world, from the free Tranco list. The ranking is also
  the proof that people use the product;
- the makers of popular AI extensions for VS Code;
- websites behind popular Hacker News stories about agents.

``judge_site`` then reads what each homepage says about itself:

  list    its title or description calls it an AI agent, it has its own
          popular website, and nothing suggests the code is public
  code    it links to its code on GitHub; the usual route takes it from there
  review  it might be one. It stays off the site, and is read again every
          week: once it is popular enough, or says plainly what it is, it
          gets listed without anyone doing anything
  no      anything else, for now; read again every three weeks

Nobody has to answer anything. ``python -m discovery.review`` shows what
is in "review", and ``known_sites.json`` can settle one by hand; an answer
there always wins. Nothing here is paid for: no model is called, and the
database isn't touched.
"""
from __future__ import annotations

import asyncio
import html
import io
import json
import logging
import random
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from discovery.config import Settings
from discovery.enums import DiscoverySource
from discovery.listing import _LOOKS_AFTER, _clauses, _is_subject
from discovery.scouts.base import Candidate, queue_candidates
from discovery.vet import vet

log = logging.getLogger(__name__)

TRANCO = "https://tranco-list.eu/top-1m.csv.zip"
MARKETPLACE = "https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery"
ALGOLIA = "https://hn.algolia.com/api/v1/search_by_date"

RULES = 1
REVIEW = "review:sites"
MAX_RANK = 200_000
MIN_INSTALLS = 50_000
MIN_POINTS = 50
# A site that is an agent keeps saying so; one that only borrows the word doesn't.
MIN_MENTIONS = 10
# Enough for the head of any page, and a limit on what a bad one can send.
MAX_BYTES = 600_000
AT_ONCE = 20
DAY = 24 * 60 * 60
# How long an answer holds. Sites change what they say about themselves,
# so a "no" is looked at again.
KEEP = {"list": 60 * DAY, "code": 30 * DAY, "review": 7 * DAY, "no": 21 * DAY, "error": 4 * DAY}
AI_TLDS = {"ai", "dev", "app", "sh", "so", "im", "build", "bot", "computer", "chat", "agency"}
# Places that host other people's projects or news.
SHARED_HOSTS = {
    "github.com", "gitlab.com", "github.io", "huggingface.co", "medium.com", "substack.com",
    "youtube.com", "x.com", "twitter.com", "reddit.com", "arxiv.org", "google.com", "notion.site",
    "vercel.app", "netlify.app", "pages.dev", "web.app", "streamlit.app", "workers.dev", "fly.dev",
    "producthunt.com", "ycombinator.com", "apple.com", "microsoft.com", "wikipedia.org", "dev.to",
}
KNOWN_PATH = Path(__file__).parent / "known_sites.json"

Verdict = Literal["list", "code", "review", "no"]


@dataclass(frozen=True)
class Home:
    """What a homepage says about itself."""

    domain: str
    title: str = ""
    site_name: str = ""
    description: str = ""
    repos: list[str] = field(default_factory=list)
    agent_count: int = 0


# ------------------------------------------------------------ reading a page

_TAG = re.compile(r"<title[^>]*>(.*?)</title>|<meta\s[^>]*>", re.I | re.S)
_KEY = re.compile(r"(?:name|property)\s*=\s*[\"']([^\"']+)", re.I)
_CONTENT = re.compile(r"content\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I | re.S)
_REPO = re.compile(r"https?://(?:www\.)?github\.com/([\w-]+/[\w.-]+)", re.I)
_NOT_OWNERS = {"features", "sponsors", "orgs", "apps", "marketplace", "about", "topics", "login", "org"}


def read_home(domain: str, page: str) -> Home:
    found: dict[str, str] = {}
    for m in _TAG.finditer(page):
        if m.group(1) is not None:
            found.setdefault("title", _tidy(m.group(1)))
        elif (k := _KEY.search(m.group(0))) and (c := _CONTENT.search(m.group(0))):
            found.setdefault(k.group(1).lower(), _tidy(c.group(1) or c.group(2) or ""))
    repos = {r.lower().removesuffix(".git") for r in _REPO.findall(page)}
    return Home(
        domain=domain,
        title=found.get("title") or found.get("og:title", ""),
        site_name=found.get("og:site_name", ""),
        description=found.get("description") or found.get("og:description", ""),
        repos=sorted(r for r in repos if r.split("/")[0] not in _NOT_OWNERS),
        agent_count=len(re.findall(r"\bagent", page, re.I)),
    )


def _tidy(s: str) -> str:
    return " ".join(html.unescape(s).split())


# ------------------------------------------------------------------ judging

# One agent, in the singular: "AI design agent", not "a platform for agents".
# The word after it must not turn it into something else ("agent cloud").
_ONE = re.compile(
    r"\b(ai|coding|autonomous|agentic|personal|general|browser|design|voice|research|software)[- ]"
    r"((?!(and|or|for|by|with|to|of|the|your)\b)[\w-]+ ){0,3}agent\b"
    r"(?=\W*$|\W+(for|that|to|in|on|from|who|which|with|and|across|built|made|powered|works?|inside)\b)|"
    r"\bagentic (ide|browser|code editor|coding (tool|assistant|platform))\b", re.I)
# A company whose product is agents: "AI Customer Support Agents".
_SEVERAL = re.compile(
    r"^\W*(enterprise )?ai ((?!(and|or|for|by|with|to|of|the|your|video|image)\b)[\w-]+ ){0,3}agents"
    r"(\W*$| (for|that) (?!(ai|agents|developers|building|testing)\b))", re.I)
# In a description only the plainest form counts: "Devin is an AI coding agent".
_IS_A = re.compile(r"^\W*([\w.'’-]+ ){1,4}is (an?|the|your)( [\w'’-]+){0,3} ?$", re.I)
# "AI teammate" and "AI video agent" are as often a slogan as a fact.
_SLOGAN = re.compile(
    r"\bai (software engineer|employee|co-?worker|teammate)s?\b|\b(video|image|photo|music)( [\w-]+)? agent\b", re.I)
_MENTIONS = re.compile(r"\b(agents?|agentic|assistant|copilot)\b", re.I)
# Sold to people who build or run agents.
_FOR_AGENTS = re.compile(
    r"\bfor (\w+ )?(ai |voice )?agents\b|\bagent(ic)? (security|infra\w*|cloud|management|governance|skills)\b|"
    r"\b(api|apis|infrastructure|security|governance|news|directory|leaderboard|benchmarks?)\b", re.I)
_OPEN = re.compile(r"\bopen[- ]?sourced?\b|\bself[- ]host", re.I)
_SOLD = re.compile(r"\b(buy|premium|this) domain\b|\bdomain (is )?for sale\b|\bparked\b", re.I)


@lru_cache(maxsize=1)
def known_sites() -> dict[str, dict[str, str]]:
    data: dict[str, dict[str, str]] = json.loads(KNOWN_PATH.read_text(encoding="utf-8"))
    return {"list": data["list"], "no": data["no"]}


def calls_itself_agent(home: Home) -> str | None:
    """The words in which the site says it is an agent, if it does."""
    for clause in _clauses(home.title):
        m = _ONE.search(clause)
        if m and _is_subject(clause, m.start()) and not _LOOKS_AFTER.search(clause):
            return clause
        if home.agent_count >= 40 and _SEVERAL.match(clause):
            return clause
    for clause in _clauses(home.description)[:1]:
        m = _ONE.search(clause)
        if m and _IS_A.match(clause[: m.start()]):
            return clause
    return None


def judge_site(home: Home, popular: bool) -> tuple[Verdict, str]:
    """Pure: no network, no database."""
    known = known_sites()
    if home.domain in known["no"]:
        return "no", known["no"][home.domain]
    if home.domain in known["list"]:
        return "list", "checked by hand"
    text = f"{home.title} {home.description}"
    if _SOLD.search(text):
        return "no", "the domain is for sale"
    says = calls_itself_agent(home)
    if says and home.repos:
        return "code", says
    if says and _OPEN.search(text):
        return "review", "says it's open source but doesn't link to its code"
    if says and (home.agent_count < MIN_MENTIONS or _SLOGAN.search(says)):
        return "review", f"could be a slogan: {says}"[:160]
    if says:
        return ("list" if popular else "review"), says[:160]
    if popular and not home.repos and not _FOR_AGENTS.search(text):
        if m := _SLOGAN.search(text):
            return "review", f"could be a slogan: {m.group(0)}"
        # Full of talk about agents: a person should look once.
        if home.agent_count >= 40 and _MENTIONS.search(text):
            return "review", f"mentions agents {home.agent_count} times"
    return "no", "doesn't call itself an agent"


def product_name(home: Home) -> str:
    """The name as the site writes it: the part of the title, or the site
    name, that matches the address. Otherwise the address itself."""
    if by_hand := known_sites()["list"].get(home.domain):
        return by_hand
    label = home.domain.split(".")[0]
    plain = re.sub(r"[^a-z0-9]", "", label.lower())
    # "gominimal.ai" is Minimal AI.
    short = re.sub(r"^(go|get|try|use|join)(?=\w{3})", "", plain)
    options = [home.site_name, *re.split(r"\s*[|:·•–—]\s*|\s+-\s+", home.title)]
    for o in options:
        o = re.sub(r"[™®©]", "", o).strip(" .,")
        same = re.sub(r"[^a-z0-9]", "", o.lower().replace("&", "and"))
        if same and len(o.split()) <= 3 and same in {
            plain, plain + "ai", plain.removesuffix("ai"), short, short + "ai"
        }:
            return o
    return label[:1].upper() + label[1:]


def candidate(home: Home, why: str, rank: int | None) -> Candidate:
    summary = home.description or home.title
    if len(summary) > 280:
        summary = summary[:280].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return Candidate(
        DiscoverySource.MANUAL,
        f"site:{home.domain}",
        {
            "name": product_name(home),
            "description": summary,
            "homepage": f"https://{home.domain}",
            "domain": home.domain,
            # What name searches look for. The address can't be mistaken
            # for an ordinary word.
            "search_phrase": home.domain,
            "listing": {
                "rules": RULES, "kind": "agent", "why": why, "closed_source": True,
                "via": "popular website", "website_rank": rank,
            },
        },
    )


# ------------------------------------------------------------ where to look


def popular_sites(archive: bytes) -> dict[str, int]:
    """Domain -> rank, for the most visited websites."""
    out: dict[str, int] = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as z, z.open(z.namelist()[0]) as f:
        for line in io.TextIOWrapper(f, encoding="utf-8"):
            rank, _, domain = line.strip().partition(",")
            if int(rank) > MAX_RANK:
                break
            out[domain.lower()] = int(rank)
    return out


def rank_of(host: str, ranks: dict[str, int]) -> int | None:
    parts = host.split(".")
    found = [ranks[d] for i in range(len(parts) - 1) if (d := ".".join(parts[i:])) in ranks]
    return min(found, default=None)


def host_of(url: str | None) -> str | None:
    host = (urlsplit(url or "").hostname or "").lower().removeprefix("www.")
    return host if "." in host else None


def own_site(host: str | None) -> bool:
    return bool(host) and not any(host == s or str(host).endswith("." + s) for s in SHARED_HOSTS)


async def extension_makers(http: httpx.AsyncClient) -> set[str]:
    """Websites behind much-installed AI extensions with no public code."""
    out: set[str] = set()
    for query in ("ai coding agent", "ai agent", "ai assistant"):
        r = await http.post(
            MARKETPLACE,
            headers={"Accept": "application/json;api-version=7.2-preview.1"},
            json={
                "filters": [{
                    "criteria": [
                        {"filterType": 8, "value": "Microsoft.VisualStudio.Code"},
                        {"filterType": 10, "value": query},
                    ],
                    "pageNumber": 1, "pageSize": 100, "sortBy": 4, "sortOrder": 0,
                }],
                "flags": 914,
            },
        )
        r.raise_for_status()
        for e in r.json()["results"][0]["extensions"]:
            installs = {s["statisticName"]: s["value"] for s in e.get("statistics") or []}
            facts = {
                p["key"]: p.get("value")
                for v in (e.get("versions") or [])[:1] for p in v.get("properties") or []
            }
            maker = e.get("publisher") or {}
            if (
                installs.get("install", 0) >= MIN_INSTALLS
                and maker.get("isDomainVerified")
                and not facts.get("Microsoft.VisualStudio.Services.Links.Source")
                and own_site(host := host_of(maker.get("domain")))
            ):
                out.add(str(host))
    return out


async def story_sites(http: httpx.AsyncClient) -> set[str]:
    """Websites behind popular Hacker News stories about agents."""
    out: set[str] = set()
    for query in ("agent", "agentic"):
        r = await http.get(
            ALGOLIA,
            params={
                "query": query, "tags": "story", "hitsPerPage": 200,
                "numericFilters": f"points>={MIN_POINTS}",
            },
        )
        r.raise_for_status()
        out |= {str(h) for s in r.json().get("hits", []) if own_site(h := host_of(s.get("url")))}
    return out


# ------------------------------------------------------------------ the job


async def fetch_home(http: httpx.AsyncClient, domain: str) -> Home | None:
    """The site's homepage, or None if it can't be read today."""
    try:
        async with http.stream("GET", f"https://{domain}") as r:
            if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
                return None
            body = b""
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) >= MAX_BYTES:
                    break
            # An old address that forwards to the product's real one.
            final = host_of(str(r.url)) or domain
            return read_home(final, body.decode(r.encoding or "utf-8", errors="replace"))
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError, LookupError, ValueError):
        return None


async def find_sites(redis_client: Any, http: httpx.AsyncClient, settings: Settings) -> dict[str, int]:
    """Look at sites we haven't judged lately; queue the ones to list."""
    r = await http.get(TRANCO, timeout=60.0)
    r.raise_for_status()
    ranks = popular_sites(r.content)
    look = {d for d in ranks if d.rsplit(".", 1)[-1] in AI_TLDS and own_site(d)}
    for source in (extension_makers, story_sites):
        try:
            look |= await source(http)
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            log.warning("sites: %s unavailable: %s", source.__name__, e)
    look |= set(known_sites()["list"])

    todo = await _unjudged(redis_client, sorted(look))
    counts: dict[str, int] = {"looked_at": len(todo)}
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(domain: str) -> None:
        async with gate:
            home = await fetch_home(http, domain)
        verdict, why = ("error", "") if home is None else judge_site(
            home, (rank_of(home.domain, ranks) or MAX_RANK + 1) <= MAX_RANK
        )
        counts[verdict] = counts.get(verdict, 0) + 1
        if home is not None:
            await _act(redis_client, http, settings, home, verdict, why, rank_of(home.domain, ranks))
        # Spread out, so that the whole list doesn't come due on one day.
        keep = int(KEEP[verdict] * random.uniform(0.7, 1.0))  # noqa: S311
        for d in {domain, home.domain if home else domain}:
            await redis_client.set(f"site:{d}", _stamp(d), ex=keep)

    for i in range(0, len(todo), 200):
        await asyncio.gather(*(one(d) for d in todo[i : i + 200]))
    log.info("sites: %s", counts)
    return counts


async def _act(
    redis_client: Any, http: httpx.AsyncClient, settings: Settings,
    home: Home, verdict: str, why: str, rank: int | None,
) -> None:
    if verdict == "list":
        await queue_candidates(redis_client, [candidate(home, why, rank)])
    elif verdict == "code":
        found = [
            Candidate(DiscoverySource.GITHUB, repo, {"full_name": repo, "github_repo": repo})
            for repo in _own_repos(home)
        ]
        await queue_candidates(redis_client, await vet(redis_client, http, settings, found))
    if verdict == "review":
        await redis_client.hset(
            REVIEW, mapping={home.domain: json.dumps({"rank": rank, "title": home.title, "why": why})}
        )
    else:
        await redis_client.hdel(REVIEW, home.domain)


def _own_repos(home: Home) -> list[str]:
    """Repos that look like the product's own, not ones it mentions."""
    label = re.sub(r"[^a-z0-9]", "", home.domain.split(".")[0])
    return [r for r in home.repos if label and label in re.sub(r"[^a-z0-9/]", "", r)][:5]


async def _unjudged(redis_client: Any, domains: list[str]) -> list[str]:
    if not domains:
        return []
    seen: Iterable[str | None] = await redis_client.mget([f"site:{d}" for d in domains])
    return [d for d, was in zip(domains, seen, strict=True) if was != _stamp(d)]


def _stamp(domain: str) -> str:
    """Changes with the rules or the hand-checked answer for this site."""
    known = known_sites()
    by_hand = "list" if domain in known["list"] else "no" if domain in known["no"] else ""
    return f"{RULES}:{by_hand}"
