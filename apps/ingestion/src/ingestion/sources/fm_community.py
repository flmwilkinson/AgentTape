"""Community signals for foundation models.

Until December 2026 the foundation-model Community pillar read
GitHub contributors and Hugging Face likes, keyed on ``github_repo``
and ``hf_model_ids``. Models are admitted from the OpenRouter
catalogue with neither set, so every model sat Unrated on Community.
Two public, no-key sources fix that:

``lmarena_votes`` (``LMArenaVotesIngestor``)
    The number of blind head-to-head votes people have cast for a
    model on LMArena, summed over its reasoning-effort entries
    ("Claude Opus 5.5" and "Claude Opus 5.5 (High)" are one model).
    It covers closed models too, which have no other community data.
    Read from the "overall" category only: the dataset repeats every
    model once per category, and those rows are subsets of the same
    votes.

``hf_derivative_models``, ``hf_likes`` and ``hf_downloads_30d``
(``HFModelHubIngestor``)
    For open-weight models, OpenRouter's catalogue names the Hugging
    Face repo (``hugging_face_id``). The Hub reports likes, 30-day
    downloads and how many models people have built on it
    (fine-tunes, adapters, quantizations, merges). Derivatives are
    the clearest community measure there is: each one is someone who
    spent compute building on the model.

Both run on the slow (daily) tier: the numbers move slowly and the
Hub call is one request per open model.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import quote

import httpx

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading
from ingestion.sources.fm_leaderboards import _name_variants, _normalize
from ingestion.sources.openrouter_pricing import MODELS, _slug

log = logging.getLogger(__name__)

# ------------------------------------------------------------- LMArena

# datasets-server ``/filter`` returns only the rows we want, in the
# same {"rows": [{"row": {...}}], "num_rows_total": n} shape as /rows.
ARENA_OVERALL = (
    "https://datasets-server.huggingface.co/filter"
    "?dataset=lmarena-ai%2Fleaderboard-dataset"
    "&config=text&split=latest"
    "&where=%22category%22%3D%27overall%27"
)
_ARENA_PAGE = 100
_ARENA_MAX_ROWS = 3000


def parse_arena_votes(body: str) -> list[tuple[str, float]]:
    """``[(model_name, vote_count), ...]`` from one datasets-server page."""
    try:
        data = json.loads(body)
    except ValueError:
        return []
    out: list[tuple[str, float]] = []
    for entry in data.get("rows") or []:
        row = (entry or {}).get("row") or {}
        name = row.get("model_name")
        votes = row.get("vote_count")
        if not name or votes is None:
            continue
        try:
            out.append((str(name), float(votes)))
        except (TypeError, ValueError):
            continue
    return out


def fm_name_index(agents: list[AgentRow]) -> list[tuple[str, Any]]:
    """Normalised slug -> agent id, shortest first, foundation models only.

    Same lookup ``FMLeaderboardsIngestor`` builds for Quality, so a
    leaderboard name lands on the same model for votes and for rating.
    Shortest first makes the substring fallback prefer the canonical
    model over its ``-batch`` / ``-free`` rows.
    """
    fms = [a for a in agents if a.entity_kind == "foundation_model"]
    norms: list[tuple[str, Any]] = []
    seen: set[str] = set()
    for a in fms:
        n = _normalize(a.slug)
        if n and n not in seen:
            seen.add(n)
            norms.append((n, a.id))
    # Second names for slugs ending in a snapshot date or "-preview"
    # (qwen-qwen3-8-max-0902, google-gemini-3-pro-preview), which
    # LMArena lists without: "Qwen3.8-Max", "Gemini 3 Pro". Only where
    # no other model already has that name.
    for a in fms:
        short = _SNAPSHOT_TAIL.sub("", a.slug)
        n = _normalize(short)
        if short != a.slug and n and n not in seen:
            seen.add(n)
            norms.append((n, a.id))
    norms.sort(key=lambda x: len(x[0]))
    return norms


_SNAPSHOT_TAIL = re.compile(r"(-preview|-\d{4}|-\d{6}|-\d{8})+$")


def match_arena_name(name: str, index: list[tuple[str, Any]]) -> Any | None:
    """The model a LMArena entry belongs to, or None.

    Stricter than the Quality matcher: the entry's name (with
    "(High)" / "-thinking" decorators stripped) must equal one of our
    slugs or be its tail, which is the provider prefix our slugs carry
    ("Claude Opus 4.6" -> anthropic-claude-opus-4-6). The looser
    "slug inside the name" direction would hand every dated snapshot's
    votes ("Mistral Large 2407", "Mistral Large 2411") to the shortest
    slug (mistral-large), and the counts are summed here.
    """
    for cand in _name_variants(name):
        norm = _normalize(cand)
        # Short names are fine here because they must match the end
        # of a slug: "GPT-5.5" -> gpt55 -> openai-gpt-5-5.
        if len(norm) < 4:
            continue
        for agent_norm, aid in index:
            if agent_norm == norm:
                return aid
        for agent_norm, aid in index:
            if agent_norm.endswith(norm):
                return aid
    return None


class LMArenaVotesIngestor(Ingestor):
    name: ClassVar[str] = "lmarena_votes"
    source: ClassVar[SignalSource] = SignalSource.LMARENA_VOTES
    tier: ClassVar[str] = "slow"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        index = fm_name_index(agents)
        if not index:
            return []
        rows = await self._fetch_rows()
        if not rows:
            return []
        totals: dict[Any, float] = {}
        for model_name, votes in rows:
            aid = match_arena_name(model_name, index)
            if aid is None:
                continue
            totals[aid] = totals.get(aid, 0.0) + votes
        captured = datetime.now(UTC)
        log.info("lmarena votes: %d rows, %d models matched", len(rows), len(totals))
        return [
            SignalReading(
                agent_id=aid,
                source=SignalSource.LMARENA_VOTES,
                value=total,
                captured_at=captured,
            )
            for aid, total in totals.items()
        ]

    async def _fetch_rows(self) -> list[tuple[str, float]]:
        headers: dict[str, str] = {}
        token = self.settings.huggingface_token
        if token:
            headers["Authorization"] = f"Bearer {token}"
        out: list[tuple[str, float]] = []
        offset = 0
        while offset < _ARENA_MAX_ROWS:
            url = f"{ARENA_OVERALL}&offset={offset}&length={_ARENA_PAGE}"
            try:
                r = await self._http.get(url, headers=headers, timeout=30.0)
            except Exception as e:  # noqa: BLE001
                log.info("lmarena page %d failed: %s", offset, e)
                break
            if r.status_code != 200:
                log.info("lmarena page %d returned %d", offset, r.status_code)
                break
            page = parse_arena_votes(r.text)
            if not page:
                break
            out.extend(page)
            try:
                total = int((r.json() or {}).get("num_rows_total") or 0)
            except ValueError:
                total = 0
            offset += _ARENA_PAGE
            if total and offset >= total:
                break
        return out


# ------------------------------------------------------- Hugging Face

HF_MODEL = (
    "https://huggingface.co/api/models/{repo}"
    "?expand[]=likes&expand[]=downloads&expand[]=childrenModelCount"
)
_HF_CONCURRENCY = 4


async def openrouter_hf_ids(
    http: httpx.AsyncClient,
) -> tuple[dict[str, str], dict[str, str]]:
    """OpenRouter catalogue -> Hugging Face repo, by model id and by slug.

    The slug map is for models whose facts payload (and so
    ``openrouter_id``) is missing; it uses the slug the promoter
    derives from the display name, as ``openrouter_pricing`` does.
    """
    try:
        r = await http.get(MODELS, timeout=30.0)
        items = (r.json() or {}).get("data") or [] if r.status_code == 200 else []
    except Exception as e:  # noqa: BLE001
        log.info("openrouter catalogue fetch failed: %s", e)
        return {}, {}
    by_id: dict[str, str] = {}
    by_slug: dict[str, str] = {}
    for m in items:
        if not isinstance(m, dict):
            continue
        repo = m.get("hugging_face_id")
        if not isinstance(repo, str) or "/" not in repo.strip():
            continue
        repo = repo.strip()
        if m.get("id"):
            by_id[str(m["id"]).lower()] = repo
        if m.get("name"):
            by_slug.setdefault(_slug(str(m["name"])), repo)
    return by_id, by_slug


def hf_repo_for(
    a: AgentRow, by_id: dict[str, str], by_slug: dict[str, str]
) -> str | None:
    """The model's Hugging Face repo: ``hf_model_ids`` first, then OpenRouter."""
    for repo in a.hf_model_ids or []:
        if isinstance(repo, str) and "/" in repo:
            return repo
    facts = a.facts if isinstance(a.facts, dict) else {}
    oid = facts.get("openrouter_id")
    if isinstance(oid, str) and oid.strip():
        found = by_id.get(oid.strip().lower())
        if found:
            return found
    return by_slug.get((a.slug or "").lower())


def derivative_count(children: Any) -> int | None:
    """Sum of fine-tunes, adapters, quantizations and merges."""
    if not isinstance(children, dict):
        return None
    total = 0
    for v in children.values():
        if isinstance(v, (int, float)) and v > 0:
            total += int(v)
    return total


class HFModelHubIngestor(Ingestor):
    """Likes, downloads and derivative count for open-weight models."""

    name: ClassVar[str] = "hf_model_hub"
    source: ClassVar[SignalSource] = SignalSource.HF_DERIVATIVE_MODELS
    tier: ClassVar[str] = "slow"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        fms = [a for a in agents if a.entity_kind == "foundation_model"]
        if not fms:
            return []
        by_id, by_slug = await openrouter_hf_ids(self._http)
        repos = {a.id: hf_repo_for(a, by_id, by_slug) for a in fms}
        unique = {r for r in repos.values() if r}
        if not unique:
            return []

        token = self.settings.huggingface_token
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        sem = asyncio.Semaphore(_HF_CONCURRENCY)

        async def one(repo: str) -> tuple[str, dict[str, Any] | None]:
            async with sem:
                try:
                    r = await self._http.get(
                        HF_MODEL.format(repo=quote(repo, safe="/")),
                        headers=headers,
                        timeout=20.0,
                    )
                except Exception as e:  # noqa: BLE001
                    log.debug("hf %s failed: %s", repo, e)
                    return repo, None
            # 401 is what the Hub returns for a repo that doesn't exist
            # (or is gated): leave the model's last reading alone.
            if r.status_code != 200:
                return repo, None
            try:
                data = r.json()
            except ValueError:
                return repo, None
            return repo, data if isinstance(data, dict) else None

        hub = dict(await asyncio.gather(*(one(r) for r in sorted(unique))))
        captured = datetime.now(UTC)
        out: list[SignalReading] = []
        for a in fms:
            data = hub.get(repos[a.id] or "")
            if not data:
                continue
            values: list[tuple[SignalSource, float | None]] = [
                (SignalSource.HF_LIKES, _num(data.get("likes"))),
                (SignalSource.HF_DOWNLOADS_30D, _num(data.get("downloads"))),
                (
                    SignalSource.HF_DERIVATIVE_MODELS,
                    _num(derivative_count(data.get("childrenModelCount"))),
                ),
            ]
            for src, v in values:
                if v is None:
                    continue
                out.append(
                    SignalReading(
                        agent_id=a.id, source=src, value=v, captured_at=captured
                    )
                )
        log.info(
            "hf model hub: %d of %d models have a repo, %d read",
            sum(1 for r in repos.values() if r),
            len(fms),
            sum(1 for v in hub.values() if v),
        )
        return out


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)
