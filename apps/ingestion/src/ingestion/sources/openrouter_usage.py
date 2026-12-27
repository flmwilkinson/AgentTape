"""Token traffic through OpenRouter, for models and for agents.

Both come from OpenRouter's Data API (https://openrouter.ai/docs), which
is CC BY 4.0: credit "Source: OpenRouter (openrouter.ai/rankings)" where
the figures are shown. It needs any OpenRouter API key
(``OPENROUTER_API_KEY``) and skips without one. Limits are 30 requests a
minute and 500 a day; a daily run makes four.

openrouter_token_volume_30d — foundation models
    ``datasets/rankings-daily`` gives tokens per day for that day's 50
    busiest models. We add up the last 30 completed days. A model that
    never made the 50 gets no reading, which is not a zero, and one that
    made it on some days is undercounted. So the scorer lets this signal
    raise a score and never lower it.

openrouter_app_tokens_30d — agents
    ``datasets/app-rankings`` gives the busiest apps over the same 30
    days, by name only. Names are matched through a hand-checked list
    (``openrouter_apps.json``), because "pi" or "Codex" could be anyone.
    Busy apps we can't match are kept in Redis (``review:apps``) for a
    person to look at with ``python -m discovery.review``: an agent people
    use heavily and we don't list shows up there.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from uuid import UUID

import httpx

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading, open_redis
from ingestion.sources.openrouter_pricing import MODELS, _slug

log = logging.getLogger(__name__)

DATASETS = "https://openrouter.ai/api/v1/datasets"
WINDOW_DAYS = 30
APPS_PAGE = 100
REVIEW_APPS = "review:apps"
APP_NAMES_PATH = Path(__file__).parent / "openrouter_apps.json"


class OpenRouterTokenVolume30dIngestor(Ingestor):
    name: ClassVar[str] = "openrouter_token_volume_30d"
    source: ClassVar[SignalSource] = SignalSource.OPENROUTER_TOKEN_VOLUME_30D
    tier: ClassVar[str] = "slow"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        key = self.settings.openrouter_api_key
        fms = [a for a in agents if a.entity_kind == "foundation_model"]
        if not key or not fms:
            return []
        rows = await _dataset(self._http, key, "rankings-daily", window(datetime.now(UTC)))
        if not rows:
            return []
        by_slug, id_by_permaslug = await _catalogue(self._http)
        tokens = tokens_by_model(rows, id_by_permaslug)
        captured = datetime.now(UTC)
        out = [
            SignalReading(
                agent_id=a.id, source=self.source, value=float(tokens[mid]), captured_at=captured
            )
            for a in fms
            if (mid := resolve_model_id(a, by_slug)) and mid in tokens
        ]
        log.info("openrouter usage: %d models in the feed, %d matched", len(tokens), len(out))
        return out


class OpenRouterAppTokens30dIngestor(Ingestor):
    name: ClassVar[str] = "openrouter_app_tokens_30d"
    source: ClassVar[SignalSource] = SignalSource.OPENROUTER_APP_TOKENS_30D
    tier: ClassVar[str] = "slow"

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        key = self.settings.openrouter_api_key
        if not key:
            return []
        span = window(datetime.now(UTC))
        rows: list[dict[str, Any]] = []
        for offset in (0, APPS_PAGE):  # the feed stops at rank 200
            rows += await _dataset(
                self._http, key, "app-rankings", {**span, "limit": APPS_PAGE, "offset": offset}
            )
        names: dict[str, str | None] = json.loads(APP_NAMES_PATH.read_text(encoding="utf-8"))["apps"]
        tokens, unmatched = tokens_by_app(rows, names)
        ids = {who: listing_for(who, agents) for who in tokens}
        if rows:
            missing = dict.fromkeys(unmatched, "name not checked yet")
            missing |= {
                n: f"not listed: {who}"
                for n, who in names.items()
                if who in tokens and ids[who] is None
            }
            await self._save_missing(rows, missing)
        captured = datetime.now(UTC)
        return [
            SignalReading(
                agent_id=agent_id, source=self.source, value=float(tokens[who]), captured_at=captured
            )
            for who, agent_id in ids.items()
            if agent_id is not None
        ]

    async def _save_missing(self, rows: list[dict[str, Any]], missing: dict[str, str]) -> None:
        """Replace the review list with this run's. Losing it costs nothing."""
        log.info("openrouter apps we can't credit: %s", ", ".join(list(missing)[:40]) or "none")
        used = {str(r.get("app_name") or "").strip(): _int(r.get("total_tokens")) for r in rows}
        try:
            redis_client = await open_redis(self.settings)
            await redis_client.delete(REVIEW_APPS)
            if missing:
                await redis_client.hset(
                    REVIEW_APPS,
                    mapping={
                        n: json.dumps({"tokens": used.get(n, 0), "why": why})
                        for n, why in missing.items()
                    },
                )
            await redis_client.aclose()
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't save the app review list: %s", e)


# ----------------------------------------------------------------- helpers


def window(now: datetime) -> dict[str, str]:
    """The last 30 completed UTC days, both ends included."""
    end: date = now.date() - timedelta(days=1)
    start = end - timedelta(days=WINDOW_DAYS - 1)
    return {"start_date": start.isoformat(), "end_date": end.isoformat()}


async def _dataset(
    http: httpx.AsyncClient, key: str, name: str, params: dict[str, Any]
) -> list[dict[str, Any]]:
    try:
        r = await http.get(
            f"{DATASETS}/{name}",
            params=params,
            headers={"Authorization": f"Bearer {key}"},
            timeout=60.0,
        )
        if r.status_code != 200:
            log.warning("openrouter %s returned %d", name, r.status_code)
            return []
        data = (r.json() or {}).get("data")
    except Exception as e:  # noqa: BLE001
        log.warning("openrouter %s failed: %s", name, e)
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


async def _catalogue(http: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, str]]:
    """The public model list, two ways.

    Promoter-style slug -> id, for agents whose facts (and so
    ``openrouter_id``) are missing, and permaslug -> id, because the
    usage feed names a dated permaslug
    ("anthropic/claude-sonnet-5.6-20261221") and not the id.
    """
    try:
        r = await http.get(MODELS, timeout=30.0)
        items = (r.json() or {}).get("data") or [] if r.status_code == 200 else []
    except Exception as e:  # noqa: BLE001
        log.info("openrouter catalogue fetch failed: %s", e)
        items = []
    by_slug: dict[str, str] = {}
    by_permaslug: dict[str, str] = {}
    for m in items:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        mid = str(m["id"])
        if m.get("name"):
            by_slug.setdefault(_slug(str(m["name"])), mid)
        if m.get("canonical_slug"):
            # "x/y" and "x/y:free" share a permaslug; the plain id wins.
            perma = str(m["canonical_slug"])
            if ":" not in mid or perma not in by_permaslug:
                by_permaslug[perma] = mid
    return by_slug, by_permaslug


def resolve_model_id(a: AgentRow, by_slug: dict[str, str]) -> str | None:
    facts = a.facts or {}
    oid = facts.get("openrouter_id") if isinstance(facts, dict) else None
    if isinstance(oid, str) and oid.strip():
        return oid.strip()
    return by_slug.get((a.slug or "").lower())


def _int(v: Any) -> int:
    # Token counts arrive as decimal strings, to survive JSON parsers.
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def tokens_by_model(
    rows: Iterable[dict[str, Any]], id_by_permaslug: dict[str, str]
) -> dict[str, int]:
    """OpenRouter id -> tokens over the window. A variant such as
    ":free" is its own listing with us, so it stays separate."""
    totals: dict[str, int] = defaultdict(int)
    for row in rows:
        perma = str(row.get("model_permaslug") or "")
        if not perma or perma == "other":
            continue
        base, _, variant = perma.partition(":")
        mid = id_by_permaslug.get(perma) if variant else None
        if mid is None:
            mid = id_by_permaslug.get(base, base).partition(":")[0]
            if variant and variant != "standard":
                mid = f"{mid}:{variant}"
        totals[mid] += _int(row.get("total_tokens"))
    return dict(totals)


def listing_for(who: str, agents: Iterable[AgentRow]) -> UUID | None:
    """The listing for a slug or, better, a GitHub "owner/name".

    Two projects can want one slug, and the wrong one may have it, so a
    repo is the safer way to say who is meant.
    """
    apps = [a for a in agents if a.entity_kind != "foundation_model"]
    if "/" not in who:
        return next((a.id for a in apps if a.slug == who), None)
    same = [
        a for a in apps if (a.github_repo or "").lower().removesuffix(".git") == who.lower()
    ]
    # Packages from the same repo are listed separately. The project's own
    # listing is named after the repo.
    same.sort(key=lambda a: a.slug not in (_slug(who.split("/")[1]), _slug(who)))
    return same[0].id if same else None


def tokens_by_app(
    rows: Iterable[dict[str, Any]], names: dict[str, str | None]
) -> tuple[dict[str, int], list[str]]:
    """(slug or repo from the list -> tokens, app names we have no entry for).

    Anyone can send any app name to OpenRouter, so if two apps share one
    we take the busier and don't add them together. A name mapped to null
    was looked at and isn't an agent we list.
    """
    lookup = {k.casefold(): v for k, v in names.items()}
    tokens: dict[str, int] = {}
    unmatched: list[str] = []
    for row in rows:
        name = str(row.get("app_name") or "").strip()
        if not name:
            continue
        if name.casefold() not in lookup:
            unmatched.append(name)
            continue
        slug = lookup[name.casefold()]
        if slug:
            tokens[slug] = max(tokens.get(slug, 0), _int(row.get("total_tokens")))
    return tokens, unmatched
