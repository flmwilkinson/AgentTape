"""Enrichment for newly-admitted agents. Nothing here is paid for.

Description
    The project's own (GitHub description, package summary, ...), or a
    templated one-liner when it has none.

Tags
    1. What the project tags itself with (GitHub topics, npm keywords).
    2. Keyword rules over its name and description.
    3. License from the GitHub or PyPI metadata.
    Only tags in the fixed taxonomy below are kept.

Embeddings
    For search and "similar agents". Made by Voyage, on its free plan, in
    one request per database window. Without ``VOYAGE_API_KEY`` there are
    none, and search matches words only.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from discovery.config import Settings
from discovery.package_owner import package_belongs_to

log = logging.getLogger(__name__)


# Fixed taxonomy — same as before, kept here so the LLM-and-rules paths
# share one source of truth.
TAXONOMY: dict[str, list[str]] = {
    "capability": [
        "code-generation",
        "code-review",
        "research",
        "browsing",
        "data-analysis",
        "automation",
        "planning",
        "tool-use",
        "rag",
        "memory",
        "multi-agent",
        "voice",
        "vision",
    ],
    "domain": [
        "general",
        "developer-tools",
        "customer-support",
        "sales",
        "finance",
        "legal",
        "healthcare",
        "education",
        "marketing",
        "ops",
        "security",
        "research",
    ],
    "license": [
        "mit",
        "apache-2.0",
        "agpl",
        "gpl",
        "bsd",
        "mpl",
        "proprietary",
        "unknown",
    ],
    "deployment": [
        "self-hosted",
        "cli",
        "library",
        "saas",
        "browser-extension",
        "ide-plugin",
        "mcp-server",
    ],
    "maturity": ["experimental", "beta", "stable"],
}

# Capability rules — substring tests over the haystack of name + description
# + topics. First-match-wins per kind so we don't end up with three
# capability tags from one keyword. Keep the lists short; the cost of a
# missed tag is low (search will still find it via text match).
CAPABILITY_RULES: list[tuple[str, list[str]]] = [
    ("code-generation", ["code", "coding", "developer", "programmer", "ide-plugin"]),
    ("browsing", ["browser", "browse", "web-agent", "puppeteer", "playwright"]),
    ("research", ["research", "literature", "paper-search", "scholar"]),
    ("data-analysis", ["analytics", "data-analysis", "tabular", "spreadsheet"]),
    ("rag", ["retrieval", "rag", "vector-store"]),
    ("memory", ["memory", "long-term-memory", "memory-system"]),
    ("planning", ["planner", "planning", "task-decomposition"]),
    ("tool-use", ["tool-use", "tools", "function-calling"]),
    ("multi-agent", ["multi-agent", "agents", "agent-network", "swarm", "crew"]),
    ("voice", ["voice", "speech", "tts", "stt", "audio"]),
    ("vision", ["vision", "image", "ocr", "screenshot"]),
    ("automation", ["automation", "workflow", "rpa"]),
]

DEPLOYMENT_RULES: list[tuple[str, list[str]]] = [
    ("mcp-server", ["mcp-server", "mcp"]),
    ("ide-plugin", ["vscode", "intellij", "jetbrains", "ide"]),
    ("browser-extension", ["chrome-extension", "firefox-extension"]),
    ("cli", ["cli", "command-line"]),
    ("saas", ["saas", "hosted"]),
    ("library", ["library", "framework"]),
]

LICENSE_NORMALIZE: dict[str, str] = {
    "mit": "mit",
    "apache 2.0": "apache-2.0",
    "apache-2.0": "apache-2.0",
    "apache license 2.0": "apache-2.0",
    "agpl-3.0": "agpl",
    "gpl-3.0": "gpl",
    "gpl-2.0": "gpl",
    "bsd-3-clause": "bsd",
    "bsd-2-clause": "bsd",
    "mpl-2.0": "mpl",
}


@dataclass
class Enrichment:
    description: str
    tags: dict[str, list[str]]
    # Auto-detected at enrichment time. Promoter merges these with
    # whatever the candidate payload already has.
    #   • detected_packages — { "npm": "<name>", "pypi": "<name>" }
    #     extracted from package.json / pyproject.toml on the GitHub
    #     repo's default branch. Empty when no repo, or repo has no
    #     publishable packaging file, or fetch failed.
    #   • model_dep_families — list of family slugs ("claude", "gpt",
    #     "gemini", ...) detected in the description. The promoter
    #     writes them as model_dep tags after admission.
    detected_packages: dict[str, str]
    model_dep_families: list[str]


# ---------------------------------------------------------------- public


async def enrich_agent(
    settings: Settings, candidate_payload: dict[str, Any], fallback_name: str
) -> Enrichment:
    """Description, tags and packages from what the project says. No paid calls."""
    desc = _description(candidate_payload, fallback_name)
    tags = _tags_from_rules(candidate_payload)

    # Auto-detect package_names from the GitHub repo (best-effort).
    repo = candidate_payload.get("github_repo") or candidate_payload.get("full_name")
    detected_packages: dict[str, str] = {}
    if repo:
        try:
            detected_packages = await detect_packages_from_github(repo)
        except Exception as e:  # noqa: BLE001
            log.debug("package auto-detect skipped for %s: %s", repo, e)

    # Auto-detect model dependency families from the description.
    model_dep_families = detect_model_dep_families(desc)

    return Enrichment(
        description=desc,
        tags=tags,
        detected_packages=detected_packages,
        model_dep_families=model_dep_families,
    )


# ---------------------------------------------------------------- description

# Common mojibake fixes. Triggered when a UTF-8 byte sequence has been
# ASCII-replaced upstream (each byte → "?") or double-decoded as
# Latin-1. Applied as exact substring substitutions because we know
# which characters source data actually uses (smart quotes, dashes,
# ellipsis); we don't want a general-purpose mojibake fixer rewriting
# legitimate punctuation.
#
# The "???" entry in particular maps the three-question-mark
# replacement of UTF-8 0xE2 0x80 0x99 (right single quote) back to a
# plain apostrophe — that's the "Mistral???s" pattern.
# Catch the regular Unicode replacement char too — same character
# class, two literal codepoints (?, U+FFFD).
_MOJI_CHARCLASS = "[?�]"

_MOJIBAKE_REGEX_FIXES: list[tuple[re.Pattern[str], str]] = [
    # Smart-quote contractions: "OpenAI???s" / "OpenAI���s" / "donâ€™t".
    # The run of 3 q-mark-likes (or the â€™ trigraph) stands in for
    # U+2019 (right single quote). word-boundary on the right keeps
    # us from over-matching mid-word.
    (re.compile(rf"{_MOJI_CHARCLASS}{{3}}(?=s\b)", re.IGNORECASE), "'"),
    (re.compile(rf"{_MOJI_CHARCLASS}{{3}}(?=t\b)", re.IGNORECASE), "'"),
    (re.compile(rf"{_MOJI_CHARCLASS}{{3}}(?=re\b)", re.IGNORECASE), "'"),
    (re.compile(rf"{_MOJI_CHARCLASS}{{3}}(?=ve\b)", re.IGNORECASE), "'"),
    (re.compile(rf"{_MOJI_CHARCLASS}{{3}}(?=ll\b)", re.IGNORECASE), "'"),
    (re.compile(rf"{_MOJI_CHARCLASS}{{3}}(?=d\b)", re.IGNORECASE), "'"),
    (re.compile(rf"{_MOJI_CHARCLASS}{{3}}(?=m\b)", re.IGNORECASE), "'"),
    # Smart-quote between letters with no leading word boundary
    # (catches "we???re", "you???ll" etc when prior patterns don't match).
    (re.compile(rf"(?<=[a-zA-Z]){_MOJI_CHARCLASS}{{3}}(?=[a-zA-Z])"), "'"),
    # Latin-1 double-decode triplet — distinctive enough to rewrite
    # blindly, never appears in legitimate text.
    (re.compile(r"â€™"), "'"),  # â€™ -> '
    (re.compile(r"â€“"), "-"),  # â€“ -> -
    (re.compile(r"â€”"), "-"),  # â€” -> -
    (re.compile(r"â€¦"), "..."),  # â€¦ -> ...
    (re.compile(r"â€œ"), "\""),  # â€œ -> "
    # Lone Unicode replacement character — drop.
    (re.compile(r"�"), ""),
]

# Legacy literal-string list — kept only because the SQL pre-filter
# in repair_mojibake.py builds a LIKE clause from these to avoid
# loading every row. Wider charclass below ensures we still rewrite
# correctly via the regex pass.
_MOJIBAKE_FIXES: list[tuple[str, str]] = [
    # Three-byte smart-quote replacements (most common).
    ("???s ", "'s "),
    ("???t ", "'t "),
    ("???re ", "'re "),
    ("???ve ", "'ve "),
    ("???ll ", "'ll "),
    ("???d ", "'d "),
    ("???m ", "'m "),
    # Latin-1 double-decode patterns ("Mistralâ€™s").
    ("â€™", "'"),
    ("â€“", "-"),
    ("â€”", "-"),
    ("â€¦", "..."),
    ("â€œ", '"'),
    ("â€", '"'),
    # Lone Unicode replacement character — drop it.
    ("�", ""),
]


def _clean_text(s: str) -> str:
    """Repair common mojibake patterns without touching valid Unicode.

    Three flavours show up in real data:

      1. Each byte of a multi-byte UTF-8 sequence ASCII-replaced with
         literal "?". A right single quote (U+2019, 3 bytes in UTF-8)
         becomes "???". OpenRouter / HF API payloads ship like this
         intermittently.

      2. Same thing but the replacement char is the Unicode
         replacement codepoint U+FFFD (renders as "?" in most fonts,
         "□" in others). The regex character class catches both.

      3. UTF-8 bytes decoded as Latin-1 then re-encoded ("â€™" for
         U+2019). Distinctive byte triplet, safe to rewrite blind.

    Idempotent — running it on already-clean text is a no-op because
    the replacement chars (', -, ", ...) don't contain "?" or U+FFFD.
    """
    for pattern, replacement in _MOJIBAKE_REGEX_FIXES:
        s = pattern.sub(replacement, s)
    return s


def _description(payload: dict[str, Any], fallback_name: str) -> str:
    raw = (
        payload.get("description")
        or payload.get("summary")
        or (payload.get("info") or {}).get("summary")
        or ""
    ).strip()
    raw = _clean_text(raw)
    if not raw:
        return f"{fallback_name}: discovered AI agent."
    if len(raw) > 280:
        raw = raw[:277].rstrip() + "..."
    if "." not in raw:
        raw = raw + "."
    # Prepend the slug-style name so the description card always leads
    # with the agent's identity — the LLM path used to do this implicitly.
    return f"{fallback_name}: {raw}"


# ---------------------------------------------------------------- tags


def _tags_from_rules(payload: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {k: [] for k in TAXONOMY}

    haystack = " ".join(
        str(x).lower()
        for x in [
            payload.get("name"),
            payload.get("full_name"),
            payload.get("description"),
            payload.get("summary"),
            *(payload.get("topics") or []),
            *(payload.get("tags") or []),
            *(payload.get("keywords") or []),
        ]
        if x
    )

    # Capability — pick up to 2 by rule order.
    for cap, kw in CAPABILITY_RULES:
        if cap not in TAXONOMY["capability"]:
            continue
        if any(k in haystack for k in kw):
            out["capability"].append(cap)
            if len(out["capability"]) >= 2:
                break

    # Deployment — pick first match.
    kind = (payload.get("listing") or {}).get("kind")
    for dep, kw in DEPLOYMENT_RULES:
        if dep not in TAXONOMY["deployment"]:
            continue
        # Most projects mention MCP; few are MCP servers.
        if dep == "mcp-server" and kind not in (None, "mcp-server"):
            continue
        if any(k in haystack for k in kw):
            out["deployment"].append(dep)
            break

    # License — normalize the SPDX from the GitHub payload or PyPI info.
    spdx = (payload.get("license") or "").strip().lower()
    if not spdx:
        spdx = ((payload.get("info") or {}).get("license") or "").strip().lower()
    if spdx:
        normalized = LICENSE_NORMALIZE.get(spdx, spdx)
        if normalized in TAXONOMY["license"]:
            out["license"].append(normalized)
        elif "proprietary" in spdx or "commercial" in spdx:
            out["license"].append("proprietary")

    # Maturity — heuristic based on stars + age.
    stars = payload.get("stargazers_count") or 0
    if stars >= 5_000:
        out["maturity"].append("stable")
    elif stars >= 500:
        out["maturity"].append("beta")
    else:
        out["maturity"].append("experimental")

    # Foundation models always carry a deployment tag of "saas" since
    # they're typically consumed via API, even when open-weights.
    if payload.get("entity_kind") == "foundation_model":
        if "saas" not in out["deployment"]:
            out["deployment"].append("saas")

    return out


# ---------------------------------------------------------------- embeddings

VOYAGE = "https://api.voyageai.com/v1/embeddings"
# Voyage's free plan takes 3 requests and 10,000 tokens a minute, so the
# hourly window sends one request that stays well under that.
EMBED_CHARS = 20_000


async def embed_listings(session: AsyncSession, settings: Settings) -> int:
    """Give listings without an embedding one, as many as fit in a request.

    Search compares them with a Voyage embedding of what was typed, and
    vectors from different models can't be compared. Until January 2027 a
    listing got one from a small local model whenever Voyage was busy. Those
    have 384 numbers and then zeros; they are replaced here too.
    """
    if not settings.voyage_api_key:
        return 0
    rows = (
        await session.execute(
            text(
                "SELECT id, name || E'\\n' || COALESCE(description, '') AS words FROM agents "
                "WHERE eligibility_status = 'admitted' AND (embedding IS NULL "
                "OR vector_norm(subvector(embedding, 385, 16)) = 0) "
                "ORDER BY embedding IS NULL DESC, created_at DESC LIMIT 200"
            )
        )
    ).all()
    batch: list[tuple[Any, str]] = []
    size = 0
    for r in rows:
        words = r.words[:2000]
        if size + len(words) > EMBED_CHARS:
            break
        batch.append((r.id, words))
        size += len(words)
    if not batch:
        return 0
    try:
        async with httpx.AsyncClient(timeout=30.0) as http:
            response = await http.post(
                VOYAGE,
                headers={"Authorization": f"Bearer {settings.voyage_api_key}"},
                json={"input": [words for _, words in batch], "model": "voyage-3"},
            )
            response.raise_for_status()
            found = {d["index"]: d["embedding"] for d in response.json()["data"]}
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.warning("embeddings skipped until the next window: %s", e)
        return 0
    await session.execute(
        text("UPDATE agents SET embedding = CAST(:v AS vector) WHERE id = :id"),
        [
            # The column has 1,536 places; voyage-3 fills 1,024.
            {"id": agent_id, "v": str(found[i] + [0.0] * (1536 - len(found[i])))}
            for i, (agent_id, _) in enumerate(batch)
            if i in found
        ],
    )
    await session.commit()
    return len(found)


# ----------------------------------------------- package auto-detect

# pyproject.toml `[project]` name extractor — robust enough for the
# common case (PEP 621 name = "..."). Tomllib would be cleaner but
# keeps us off a 3.11+ dependency floor.
_PYPROJECT_NAME = re.compile(
    r"^\s*name\s*=\s*\"(?P<name>[A-Za-z0-9._-]+)\"",
    re.MULTILINE,
)


async def detect_packages_from_github(repo: str) -> dict[str, str]:
    """Read package.json + pyproject.toml from a GitHub repo's default
    branch and return a dict of detected ecosystem -> package name.

    repo: ``"owner/name"`` form. Uses raw.githubusercontent.com which
    follows the default branch via the ``HEAD`` ref alias, so it works
    regardless of whether the project uses ``main`` or ``master`` (or
    something exotic). Two GET requests, capped at 3s each — slow
    repos / network blips bail out silently and leave the row's
    package_names empty for the seed file or the next run to fix.

    A name is kept only if the registry says the package comes from this
    repo (see package_owner): unpublished names often belong to someone
    else, whose downloads would be credited to this agent. The seed
    file's manual mapping always wins (the promoter merges, never
    overwrites).
    """
    import httpx

    out: dict[str, str] = {}
    base = f"https://raw.githubusercontent.com/{repo}/HEAD"
    async with httpx.AsyncClient(timeout=3.0, follow_redirects=True) as http:
        # package.json — JSON, the standard root file for npm projects.
        try:
            r = await http.get(f"{base}/package.json")
            if r.status_code == 200:
                import json as _json
                data = _json.loads(r.text)
                name = data.get("name")
                # Skip workspace placeholder names that aren't published.
                if isinstance(name, str) and name and not name.startswith("@types/"):
                    out["npm"] = name
        except Exception as e:  # noqa: BLE001
            log.debug("package.json fetch failed for %s: %s", repo, e)

        # pyproject.toml — fall back to setup.cfg if absent. The PEP 621
        # `[project] name = "..."` is what most modern Python projects
        # use; the legacy `setup.py` name field is harder to parse
        # statically so we don't bother.
        try:
            r = await http.get(f"{base}/pyproject.toml")
            if r.status_code == 200:
                m = _PYPROJECT_NAME.search(r.text)
                if m:
                    out["pypi"] = m.group("name")
        except Exception as e:  # noqa: BLE001
            log.debug("pyproject.toml fetch failed for %s: %s", repo, e)

        for ecosystem, name in list(out.items()):
            if await package_belongs_to(http, ecosystem, name, repo) is not True:
                del out[ecosystem]

    return out


# --------------------------------------------- model_dep family detect

# Family-level regexes. Keep these specific enough that "we don't use
# Claude" doesn't trigger — match phrasings that commit the project to
# the model. Order doesn't matter; the result set is a sorted list of
# unique families.
_MODEL_DEP_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Claude — Anthropic.
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+(?:anthropic[' ’]?s\s+)?claude\b",
                re.IGNORECASE), "claude"),
    # GPT / ChatGPT / OpenAI — collapse onto a single "gpt" family.
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+(?:openai[' ’]?s\s+)?(?:gpt|chatgpt)\b",
                re.IGNORECASE), "gpt"),
    # Gemini — Google.
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+(?:google[' ’]?s\s+)?gemini\b",
                re.IGNORECASE), "gemini"),
    # DeepSeek.
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+deepseek\b",
                re.IGNORECASE), "deepseek"),
    # Llama (Meta).
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+(?:meta[' ’]?s\s+)?llama\b",
                re.IGNORECASE), "llama"),
    # Mistral.
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+mistral\b",
                re.IGNORECASE), "mistral"),
    # Qwen (Alibaba).
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+qwen\b",
                re.IGNORECASE), "qwen"),
    # Grok (xAI).
    (re.compile(r"\b(?:powered\s+by|built\s+on|uses|using|integrates\s+with|"
                r"works\s+with|via)\s+(?:xai[' ’]?s\s+)?grok\b",
                re.IGNORECASE), "grok"),
]


def detect_model_dep_families(text: str) -> list[str]:
    """Pull family-level model dependencies out of free text.

    Conservative on purpose: only matches when the description
    *commits* the project to a model ("powered by Claude", "built on
    GPT-4"). Bare mentions like "supports Claude and GPT" are caught
    too — the prefix list is intentionally generous because we'd
    rather over-tag than miss the headline case. The display chip
    just says "Built on Claude" so a false positive is low-cost.
    """
    if not text:
        return []
    found: set[str] = set()
    for pattern, family in _MODEL_DEP_PATTERNS:
        if pattern.search(text):
            found.add(family)
    return sorted(found)
