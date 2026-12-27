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
from ingestion.write import insert_events, publish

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

    One query for all of them. It was nine per agent, 30,000 an hour.
    """
    settings = settings or Settings()
    rows = (
        await session.execute(
            text(
                """
                SELECT a.id, a.slug, a.entity_kind, a.manipulation_flags,
                       stars.value::float8 AS stars_now,
                       stars_past.value::float8 AS stars_24h_ago,
                       contributors.value::float8 AS contributors,
                       commits.value::float8 AS commits_7d,
                       hf.value::float8 AS hf_now,
                       hf_past.value::float8 AS hf_24h_ago,
                       hn.value::float8 AS hn_now,
                       hn_past.values AS hn_past
                FROM agents a
                LEFT JOIN latest_signals stars
                    ON stars.agent_id = a.id AND stars.source = 'github_stars'
                LEFT JOIN latest_signals contributors
                    ON contributors.agent_id = a.id
                    AND contributors.source = 'github_contributors'
                LEFT JOIN latest_signals commits
                    ON commits.agent_id = a.id AND commits.source = 'github_commits_7d'
                LEFT JOIN latest_signals hf
                    ON hf.agent_id = a.id AND hf.source = 'hf_downloads_30d'
                LEFT JOIN latest_signals hn
                    ON hn.agent_id = a.id AND hn.source = 'hn_mentions_7d'
                LEFT JOIN LATERAL (
                    SELECT value FROM signals
                    WHERE agent_id = stars.agent_id AND source = 'github_stars'
                      AND captured_at <= :day_ago
                    ORDER BY captured_at DESC LIMIT 1
                ) stars_past ON true
                LEFT JOIN LATERAL (
                    SELECT value FROM signals
                    WHERE agent_id = hf.agent_id AND source = 'hf_downloads_30d'
                      AND captured_at <= :day_ago
                    ORDER BY captured_at DESC LIMIT 1
                ) hf_past ON true
                LEFT JOIN LATERAL (
                    SELECT array_agg(p.value::float8 ORDER BY p.captured_at DESC) AS values
                    FROM (
                        SELECT value, captured_at FROM signals
                        WHERE agent_id = hn.agent_id AND source = 'hn_mentions_7d'
                          AND hn.value > 0
                        ORDER BY captured_at DESC LIMIT 10
                    ) p
                ) hn_past ON true
                WHERE a.eligibility_status = 'admitted'
                """
            ),
            {"day_ago": datetime.now(UTC) - timedelta(hours=24)},
        )
    ).all()

    now = datetime.now(UTC)
    flagged = 0
    updates: list[tuple[UUID, str | None]] = []
    announcements: list[tuple[str | None, dict[str, Any]]] = []
    for row in rows:
        kind = row.entity_kind or "application"
        merged, new_rules = merge_flags(
            row.manipulation_flags,
            _evaluate(row, settings, entity_kind=kind),
            entity_kind=kind,
            ttl_days=settings.manipulation_flag_ttl_days,
            now=now,
        )
        if merged:
            flagged += 1
        if merged != (row.manipulation_flags or {}):
            # The whole set, so expired and exempt entries disappear.
            updates.append((row.id, json.dumps(merged) if merged else None))
        if new_rules:
            announcements.append(
                (
                    row.slug,
                    {
                        "kind": "agent_flagged",
                        "agent_id": str(row.id),
                        "agent_slug": row.slug,
                        "flags": {rule: merged[rule] for rule in new_rules},
                    },
                )
            )
    if updates:
        await session.execute(
            text(
                """
                UPDATE agents SET manipulation_flags = CAST(t.flags AS jsonb)
                FROM unnest(CAST(:ids AS uuid[]), CAST(:flags AS text[])) AS t(id, flags)
                WHERE agents.id = t.id
                """
            ),
            {"ids": [i for i, _ in updates], "flags": [f for _, f in updates]},
        )
    await insert_events(session, "agent_flagged", [p for _, p in announcements])
    await session.commit()
    await publish(redis_client, announcements)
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


def _evaluate(row: Any, settings: Settings, *, entity_kind: str) -> list[Flag]:
    """Every rule against one agent's row from ``run_integrity_checks``."""
    exempt = EXEMPT_RULES.get(entity_kind, frozenset())
    flags: list[Flag | None] = []
    if row.stars_now is not None:
        flags.append(
            detect_star_spike_without_contrib_diversity(
                stars_now=row.stars_now,
                stars_24h_ago=row.stars_24h_ago,
                contributor_count=row.contributors,
                settings=settings,
            )
        )
    if row.hf_now is not None:
        flags.append(
            detect_hf_surge_without_github(
                hf_downloads_now=row.hf_now,
                hf_downloads_24h_ago=row.hf_24h_ago,
                stars_now=row.stars_now,
                stars_24h_ago=row.stars_24h_ago,
                commits_7d=row.commits_7d,
                settings=settings,
            )
        )
    if row.hn_now is not None and "coordinated_hn_posting" not in exempt:
        # The newest reading may not be in the hourly history yet.
        recent = list(row.hn_past or [])
        if not recent or recent[0] != row.hn_now:
            recent.insert(0, row.hn_now)
        flags.append(
            detect_coordinated_hn_posting(
                hn_mentions_now=row.hn_now,
                hn_mentions_recent=recent[:10],
                settings=settings,
            )
        )
    return [f for f in flags if f]
