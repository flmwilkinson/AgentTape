"""Manipulation detection.

Three rules from the spec:

1. ``star_spike_no_contrib_diversity`` —
   GitHub stars jumped >10x in 24h while the contributor count is small.
   Classic farmed-stars pattern: a small repo with a dozen contributors
   doesn't organically pull tens of thousands of new stargazers in a day.

2. ``hf_surge_no_github`` —
   HF downloads surged but no commits, no fork count change, no star
   change on the linked GitHub repo over the same window. Could be an
   honest cache-miss flood, but more often it's bot-driven.

3. ``coordinated_hn_posting`` —
   ``hn_mentions_7d`` jumped sharply in the last fast-tier window. We
   don't have per-poster identity in our store (that lives in the
   discovery payload), so this rule is a leading indicator: it flags
   for review rather than concluding fraud.

Flags accumulate on ``agents.manipulation_flags`` as a JSON object keyed
by rule name; each entry has the captured-at, the values that triggered
it, and a one-line ``reason``. ``agent_flagged`` events go to the
events table and Redis so the realtime UI can show a badge instantly.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ingestion.config import Settings
from ingestion.enums import SignalSource

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Flag:
    rule: str
    reason: str
    details: dict[str, Any]


# ---------------------------------------------------------------- rules


def detect_star_spike_without_contrib_diversity(
    *,
    stars_now: float,
    stars_24h_ago: float | None,
    contributor_count: float | None,
    settings: Settings,
) -> Flag | None:
    if stars_24h_ago is None or stars_24h_ago == 0:
        return None
    multiplier = stars_now / stars_24h_ago
    if multiplier < settings.star_spike_24h_multiplier:
        return None
    if (contributor_count or 0) >= settings.min_contributors_for_organic_spike:
        return None
    return Flag(
        rule="star_spike_no_contrib_diversity",
        reason=(
            f"stars {stars_24h_ago:.0f} -> {stars_now:.0f} ({multiplier:.1f}x) "
            f"with only {contributor_count or 0:.0f} contributors"
        ),
        details={
            "stars_24h_ago": stars_24h_ago,
            "stars_now": stars_now,
            "multiplier": multiplier,
            "contributor_count": contributor_count,
        },
    )


def detect_hf_surge_without_github(
    *,
    hf_downloads_now: float,
    hf_downloads_24h_ago: float | None,
    stars_now: float | None,
    stars_24h_ago: float | None,
    commits_7d: float | None,
    settings: Settings,
) -> Flag | None:
    if hf_downloads_24h_ago is None or hf_downloads_24h_ago == 0:
        return None
    hf_mult = hf_downloads_now / hf_downloads_24h_ago
    if hf_mult < settings.spike_multiplier:
        return None
    star_delta = (
        (stars_now - stars_24h_ago)
        if (stars_now is not None and stars_24h_ago is not None)
        else None
    )
    # Star growth in line with HF surge would be normal coordinated launch.
    # Bot floods are characterized by HF surge AND a flat GitHub side.
    if star_delta is not None and stars_24h_ago and (star_delta / stars_24h_ago) >= 0.10:
        return None
    if (commits_7d or 0) > 0:
        # Active development could explain a real download surge.
        return None
    return Flag(
        rule="hf_surge_no_github",
        reason=(
            f"hf downloads {hf_downloads_24h_ago:.0f} -> {hf_downloads_now:.0f} "
            f"({hf_mult:.1f}x) with no github activity"
        ),
        details={
            "hf_downloads_24h_ago": hf_downloads_24h_ago,
            "hf_downloads_now": hf_downloads_now,
            "stars_now": stars_now,
            "stars_24h_ago": stars_24h_ago,
            "commits_7d": commits_7d,
        },
    )


def detect_coordinated_hn_posting(
    *,
    hn_mentions_now: float,
    hn_mentions_recent: list[float],
    settings: Settings,
) -> Flag | None:
    """Sharp jump versus the rolling baseline of recent fast-tier ticks."""
    if not hn_mentions_recent:
        return None
    # Use the median of the last few readings as the baseline; means are
    # too easily perturbed by the very spike we're trying to detect.
    base = sorted(hn_mentions_recent)[len(hn_mentions_recent) // 2]
    if base <= 1:
        return None
    if hn_mentions_now < base * settings.spike_multiplier * 2:
        return None
    return Flag(
        rule="coordinated_hn_posting",
        reason=(
            f"hn mentions baseline ~{base:.0f} -> {hn_mentions_now:.0f} "
            f"({hn_mentions_now / base:.1f}x in one window)"
        ),
        details={
            "baseline": base,
            "now": hn_mentions_now,
            "history": hn_mentions_recent,
        },
    )


# ---------------------------------------------------------------- driver


async def run_integrity_checks(
    session: AsyncSession,
    redis_client: Any,
    settings: Settings | None = None,
) -> dict[str, int]:
    """Re-evaluate manipulation rules over every admitted agent.

    Runs once per database window. All the readings the rules need are
    loaded up front, one query per kind of lookup, rather than eight
    queries per agent.
    """
    settings = settings or Settings()
    rows = (
        await session.execute(
            text(
                """
                SELECT id, entity_kind, manipulation_flags FROM agents
                WHERE eligibility_status = 'admitted'
                """
            )
        )
    ).all()

    now = datetime.now(UTC)
    readings = await _load_readings(session, now)
    flagged = 0
    for agent_id, entity_kind, existing in rows:
        kind = entity_kind or "application"
        flags = evaluate(readings, agent_id, settings, entity_kind=kind)
        merged, new_rules = merge_flags(
            existing,
            flags,
            entity_kind=kind,
            ttl_days=settings.manipulation_flag_ttl_days,
            now=now,
        )
        if merged:
            flagged += 1
        if merged != (existing or {}):
            await _persist_flags(session, redis_client, agent_id, merged, new_rules)
    await session.commit()
    log.info("integrity: %d agents flagged of %d admitted", flagged, len(rows))
    return {"agents_checked": len(rows), "flagged": flagged}


# Rules that don't apply to an entity kind. A foundation-model launch
# is exactly the "sharp HN jump" shape the HN rule looks for, and with
# no per-poster identity nothing distinguishes it from astroturfing;
# the rule was written for small app repos. Claude Opus 5 and 5.5 were
# both flagged on release, which zeroed their Adoption for as long as
# the flag lived (forever, before the TTL in ``merge_flags``).
EXEMPT_RULES: dict[str, frozenset[str]] = {
    "foundation_model": frozenset({"coordinated_hn_posting"}),
}


def merge_flags(
    existing: dict[str, Any] | None,
    flags: list[Flag],
    *,
    entity_kind: str,
    ttl_days: int,
    now: datetime,
) -> tuple[dict[str, Any], list[str]]:
    """Next flag set for an agent, plus the rules newly raised in it.

    Flags are evidence for review, not a permanent verdict: a flag
    that stops re-firing expires ``ttl_days`` after it was last
    raised, and rules the agent's kind is exempt from are dropped. A
    rule that fires again refreshes its timestamp.
    """
    exempt = EXEMPT_RULES.get(entity_kind, frozenset())
    kept: dict[str, Any] = {}
    for rule, entry in (existing or {}).items():
        if rule in exempt or not isinstance(entry, dict):
            continue
        if _age_days(entry.get("captured_at"), now) > ttl_days:
            continue
        kept[rule] = entry
    active_before = set(kept)
    new_rules: list[str] = []
    for f in flags:
        if f.rule in exempt:
            continue
        if f.rule not in active_before:
            new_rules.append(f.rule)
        kept[f.rule] = {
            "reason": f.reason,
            "captured_at": now.isoformat(),
            "details": f.details,
        }
    return kept, new_rules


def _age_days(captured_at: Any, now: datetime) -> float:
    """Days since the flag was raised. Entries without a parseable
    timestamp count as fresh so a malformed row can't drop a flag."""
    if not isinstance(captured_at, str):
        return 0.0
    try:
        ts = datetime.fromisoformat(captured_at)
    except ValueError:
        return 0.0
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return (now - ts).total_seconds() / 86400


@dataclass
class Readings:
    """Values the rules compare, keyed by (agent, source)."""

    latest: dict[tuple[UUID, str], float]
    day_ago: dict[tuple[UUID, str], float]
    recent_hn: dict[UUID, list[float]]


def evaluate(
    readings: Readings,
    agent_id: UUID,
    settings: Settings,
    *,
    entity_kind: str = "application",
) -> list[Flag]:
    def latest(source: SignalSource) -> float | None:
        return readings.latest.get((agent_id, source.value))

    def day_ago(source: SignalSource) -> float | None:
        return readings.day_ago.get((agent_id, source.value))

    stars_now = latest(SignalSource.GITHUB_STARS)
    stars_24h_ago = day_ago(SignalSource.GITHUB_STARS)
    contributors = latest(SignalSource.GITHUB_CONTRIBUTORS)
    commits_7d = latest(SignalSource.GITHUB_COMMITS_7D)
    hf_now = latest(SignalSource.HF_DOWNLOADS_30D)
    hf_24h_ago = day_ago(SignalSource.HF_DOWNLOADS_30D)
    hn_now: float | None = None
    hn_recent: list[float] = []
    if "coordinated_hn_posting" not in EXEMPT_RULES.get(entity_kind, frozenset()):
        hn_recent = readings.recent_hn.get(agent_id, [])
        hn_now = hn_recent[0] if hn_recent else None

    flags: list[Flag] = []
    if stars_now is not None:
        f1 = detect_star_spike_without_contrib_diversity(
            stars_now=stars_now,
            stars_24h_ago=stars_24h_ago,
            contributor_count=contributors,
            settings=settings,
        )
        if f1:
            flags.append(f1)
    if hf_now is not None:
        f2 = detect_hf_surge_without_github(
            hf_downloads_now=hf_now,
            hf_downloads_24h_ago=hf_24h_ago,
            stars_now=stars_now,
            stars_24h_ago=stars_24h_ago,
            commits_7d=commits_7d,
            settings=settings,
        )
        if f2:
            flags.append(f2)
    if hn_now is not None:
        f3 = detect_coordinated_hn_posting(
            hn_mentions_now=hn_now,
            hn_mentions_recent=hn_recent,
            settings=settings,
        )
        if f3:
            flags.append(f3)
    return flags


# ---------------------------------------------------------------- queries


_VALUES_SQL = """
    SELECT a.id AS agent_id, src.name AS source, v.value::float AS value
    FROM agents a
    CROSS JOIN unnest(CAST(:sources AS text[])) AS src(name)
    CROSS JOIN LATERAL (
        SELECT s.value FROM signals s
        WHERE s.agent_id = a.id
          AND s.source = CAST(src.name AS signal_source)
          AND s.captured_at <= :cutoff
        ORDER BY s.captured_at DESC LIMIT :n
    ) v
    WHERE a.eligibility_status = 'admitted'
"""


async def _load_readings(session: AsyncSession, now: datetime) -> Readings:
    async def values(
        sources: list[SignalSource], cutoff: datetime, n: int = 1
    ) -> list[Any]:
        rows = await session.execute(
            text(_VALUES_SQL),
            {"sources": [s.value for s in sources], "cutoff": cutoff, "n": n},
        )
        return list(rows)

    # A day ahead, so a slightly fast clock can't hide the newest reading.
    ahead = now + timedelta(days=1)
    latest = await values(
        [
            SignalSource.GITHUB_STARS,
            SignalSource.GITHUB_CONTRIBUTORS,
            SignalSource.GITHUB_COMMITS_7D,
            SignalSource.HF_DOWNLOADS_30D,
        ],
        ahead,
    )
    day_ago = await values(
        [SignalSource.GITHUB_STARS, SignalSource.HF_DOWNLOADS_30D],
        now - timedelta(hours=24),
    )
    recent_hn: dict[UUID, list[float]] = {}
    # Newest first within each agent (the lateral's order).
    for r in await values([SignalSource.HN_MENTIONS_7D], ahead, n=10):
        recent_hn.setdefault(r.agent_id, []).append(float(r.value))
    return Readings(
        latest={(r.agent_id, r.source): float(r.value) for r in latest},
        day_ago={(r.agent_id, r.source): float(r.value) for r in day_ago},
        recent_hn=recent_hn,
    )


# ---------------------------------------------------------------- persist


async def _persist_flags(
    session: AsyncSession,
    redis_client: Any,
    agent_id: UUID,
    flag_obj: dict[str, Any],
    new_rules: list[str],
) -> None:
    """Store the merged flag set (the whole set, so expired and exempt
    entries actually disappear) and announce newly raised rules."""
    await session.execute(
        text(
            """
            UPDATE agents
            SET manipulation_flags = CASE
                WHEN :empty THEN NULL ELSE CAST(:flags AS jsonb) END
            WHERE id = :id
            """
        ),
        {"id": agent_id, "flags": json.dumps(flag_obj), "empty": not flag_obj},
    )
    if not new_rules:
        return
    # Look up the agent slug so we can address events.agent.<slug>.
    slug_row = await session.execute(
        text("SELECT slug FROM agents WHERE id = :id"), {"id": agent_id}
    )
    slug = slug_row.scalar_one_or_none()

    payload = {
        "kind": "agent_flagged",
        "agent_id": str(agent_id),
        "agent_slug": slug,
        "flags": {rule: flag_obj[rule] for rule in new_rules},
    }
    await session.execute(
        text(
            """
            INSERT INTO events (id, kind, agent_id, payload)
            VALUES (gen_random_uuid(), CAST('agent_flagged' AS event_kind), :id, CAST(:p AS jsonb))
            """
        ),
        {"id": agent_id, "p": json.dumps(payload)},
    )
    body = json.dumps(payload)
    try:
        await redis_client.publish("events.global", body)
        if slug:
            await redis_client.publish(f"events.agent.{slug}", body)
    except Exception as e:  # noqa: BLE001
        log.warning("redis publish (flag) failed: %s", e)
