"""/sectors — sector-level rollup for capability / deployment / maturity.

For each tag value within a kind, returns the count of admitted agents,
the average AgentScore now, the average 7 days ago, and a verdict
classification (booming / growing / steady / cooling / declining) so a
reader can answer "which sector is heating up" at a glance.

This drives /sectors on the web app — an index of indexes, basically.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from agenttape_api.reader import ReaderDep

router = APIRouter(prefix="/sectors", tags=["sectors"])


@router.get("/{kind}/{value}/history")
async def get_sector_history(
    reader: ReaderDep,
    kind: str,
    value: str,
    window: str = Query("30d", pattern="^(1d|7d|30d|90d|all)$"),
) -> list[dict[str, Any]]:
    """Time-bucketed average AgentScore for the cohort tagged (kind, value).

    Hourly points for 1d and 7d, daily beyond. Each point averages the
    score every member had at that moment.
    """
    return await reader.sector_history(kind=kind, value=value, window=window)


@router.get("")
async def get_sectors(
    reader: ReaderDep,
    kind: str = Query("capability", pattern="^(capability|deployment|maturity)$"),
    window: str = Query("7d", pattern="^(1d|7d|30d)$"),
) -> list[dict[str, Any]]:
    return await reader.sectors(kind=kind, window=window)


@router.get("/top")
async def get_sectors_top(
    reader: ReaderDep,
    kind: str = Query("capability", pattern="^(capability|deployment|maturity)$"),
    top: int = Query(3, ge=1, le=10),
    entity_kind: str | None = Query(
        None, pattern="^(application|foundation_model)$"
    ),
) -> list[dict[str, Any]]:
    """Top-N agents per tag value, in one query.

    Why this endpoint exists: the Floor's "find the right agent" rail
    used to fan out N parallel ``/agents?tag_kind=…`` calls (one per
    capability), each running the heavy listing query (joins to
    current_scores, two LATERALs, the global rank subquery). With ten
    capabilities under a 2-second client-side timeout, enough of those
    calls timed out that the rail came back empty for production
    users — the same data /sectors and /search were happily serving
    via single queries.

    A single ROW_NUMBER OVER (PARTITION BY tag_value ORDER BY score)
    does the same job in one round-trip and produces the exact shape
    the rail needs: per tag value, the top-N agents with their slug,
    name, score, and external links.

    Each agent row carries only what the rail renders. If a richer
    payload is needed downstream the caller can /agents/<slug> for
    the detail.
    """
    return await reader.sectors_top(kind=kind, top=top, entity_kind=entity_kind)
