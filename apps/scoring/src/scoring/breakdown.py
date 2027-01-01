"""The working behind each pillar, as the site shows it.

``compute_for_agent`` records what it read and how each reading scored.
This turns that into one line per metric: its score out of 100 and its
share of the pillar. The shares times the scores add up to the pillar,
so a reader can check it. Kept in Redis: the page needs only the latest,
and the database bills for every row.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any
from uuid import UUID

log = logging.getLogger(__name__)

KEY = "score:breakdown"
Group = tuple[str, tuple[str, ...], bool]  # name, sources, counts its best


def pillar_breakdown(
    inputs: dict[str, Any], groups: Sequence[Group] = (), bonus: float = 0.0, speed_share: float = 0.3
) -> dict[str, Any]:
    """Metrics with their scores and shares, and what else shaped the pillar.

    ``bonus`` is what each smaller channel adds in a group that counts
    its best one. ``speed_share`` is the part of Efficiency that isn't price.
    """
    scored = {
        k: v for k, v in inputs.items() if isinstance(v, dict) and "scaled" in v and k != "value"
    }
    shares: dict[str, float] = {}
    if "groups" in inputs:
        summary = inputs["groups"]
        total = sum(g["weight"] for g in summary.values() if "status" not in g)
        for name, sources, best in groups:
            ranked = sorted((s for s in sources if s in scored), key=lambda s: -scored[s]["scaled"])
            counted = "status" not in summary.get(name, {"status": "no_data"})
            weight = summary[name]["weight"] / total if counted and total else 0.0
            for i, s in enumerate(ranked):
                part = (1.0 if i == 0 else bonus) if best else 1.0 / len(ranked)
                shares[s] = weight * part
    elif "value" in inputs:
        shares = dict.fromkeys(scored, speed_share)
    else:
        shares = {s: 1.0 / len(scored) for s in scored}

    metrics = [
        {
            "source": s,
            "score": round(v["scaled"], 2),
            "share": round(shares.get(s, 0.0), 4),
            "raw": v.get("now", v.get("raw")),
            "before": v.get("then"),
        }
        for s, v in scored.items()
    ]
    if value := inputs.get("value"):
        metrics.append(
            {
                "source": value["basis"],
                "score": round(value["scaled"], 2),
                "share": round(1.0 - sum(shares.values()), 4),
                "raw": value["price"],
                "before": None,
            }
        )
    metrics.sort(key=lambda m: (-m["share"], m["source"]))
    out: dict[str, Any] = {
        "metrics": metrics,
        "missing": sorted(
            k for k, v in inputs.items() if isinstance(v, dict) and v.get("status") in ("no_data", "zero")
        ),
    }
    if capped := inputs.get("capped_by_quality"):
        out["capped_at"] = round(capped["cap"], 2)
    if filled := inputs.get("missing_groups_at_median") or inputs.get("filled_to_three_signals"):
        out["typical"] = round(filled["median"], 2)
    return out


async def store_breakdowns(redis_client: Any, rows: dict[UUID, dict[str, Any]]) -> None:
    """Best effort: the scores are already stored without it."""
    items = [(str(k), json.dumps(v, separators=(",", ":"))) for k, v in rows.items()]
    try:
        for i in range(0, len(items), 500):
            await redis_client.hset(KEY, mapping=dict(items[i : i + 500]))
    except Exception as e:  # noqa: BLE001
        log.warning("score breakdowns not stored: %s", e)
