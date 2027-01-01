"""/agents endpoints."""
from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from agenttape_api.reader import ReaderDep
from agenttape_api.schemas import (
    AgentDetail,
    AgentSummary,
    BenchmarkResultOut,
    Page,
    PillarBreakdown,
    SignalSeries,
    SimilarAgent,
)

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("", response_model=Page[AgentSummary])
async def list_agents(
    reader: ReaderDep,
    q: str | None = Query(None, description="Substring match on slug/name/description"),
    tag_kind: str | None = Query(None, description="Filter by tag kind (capability/domain/...)"),
    tag_value: str | None = Query(None, description="Filter by tag value"),
    entity_kind: str | None = Query(
        None, pattern="^(application|foundation_model|framework|mcp_server)$"
    ),
    sort: str = Query("score", pattern="^(score|discovered|name)$"),
    limit: int = Query(20, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[AgentSummary]:
    items, total = await reader.list_agents(
        q=q,
        tag_kind=tag_kind,
        tag_value=tag_value,
        entity_kind=entity_kind,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return Page[AgentSummary](
        items=cast("list[AgentSummary]", items), total=total, limit=limit, offset=offset
    )


@router.get("/{slug}", response_model=AgentDetail)
async def get_agent(
    reader: ReaderDep,
    slug: str,
) -> AgentDetail:
    detail = await reader.get_agent_by_slug(slug)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
    # Derived badges — computed at request time and dropped onto the
    # detail payload. None when there isn't enough data to decide
    # (agent <60d old, no OpenRouter reading yet, etc.).
    detail["retention"] = await reader.compute_retention_badge(
        detail["id"]
    )
    if detail.get("entity_kind") == "foundation_model":
        detail["openrouter_rank"] = await reader.compute_openrouter_rank(
            detail["id"]
        )
    return AgentDetail(**detail)


@router.get("/{slug}/signals", response_model=list[SignalSeries])
async def get_agent_signals(
    reader: ReaderDep,
    slug: str,
    sources: list[str] | None = Query(None, description="Filter by signal_source values"),
    window: str = Query("30d", pattern="^(1h|1d|7d|30d|90d|all)$"),
    limit: int = Query(2000, ge=1, le=10_000),
) -> list[SignalSeries]:
    agent_id = await reader.get_agent_id(slug)
    if agent_id is None:
        raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
    since = _window_to_since(window)
    series = await reader.signals_for_agent(
        agent_id=agent_id,
        sources=sources,
        since=since,
        limit=limit,
    )
    return [SignalSeries(**s) for s in series]


@router.get("/{slug}/score-history")
async def get_agent_score_history(
    reader: ReaderDep,
    slug: str,
    window: str = Query("30d", pattern="^(1h|1d|7d|30d|90d|all)$"),
    limit: int = Query(2000, ge=1, le=10_000),
) -> list[dict[str, Any]]:
    """Score timeseries for one agent. Used by /compare's overlay chart."""
    agent_id = await reader.get_agent_id(slug)
    if agent_id is None:
        raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
    since = _window_to_since(window)
    return await reader.agent_score_history(
        agent_id=agent_id, since=since, limit=limit
    )


@router.get("/{slug}/benchmarks", response_model=list[BenchmarkResultOut])
async def get_agent_benchmarks(
    reader: ReaderDep,
    slug: str,
) -> list[BenchmarkResultOut]:
    agent_id = await reader.get_agent_id(slug)
    if agent_id is None:
        raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
    rows = await reader.benchmarks_for_agent(agent_id)
    return [BenchmarkResultOut(**r) for r in rows]


@router.get("/{slug}/breakdown", response_model=dict[str, PillarBreakdown])
async def get_agent_breakdown(reader: ReaderDep, slug: str) -> dict[str, PillarBreakdown]:
    """How each pillar was worked out: every metric's score out of 100
    and its share. Empty until the next hourly update has scored it."""
    agent_id = await reader.get_agent_id(slug)
    if agent_id is None:
        raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
    found = await reader.breakdown_for_agent(agent_id)
    return {k: PillarBreakdown(**v) for k, v in found.items()}


@router.get("/{slug}/signals.csv")
async def get_agent_signals_csv(
    reader: ReaderDep,
    slug: str,
    window: str = Query("30d", pattern="^(7d|30d|90d|all)$"),
) -> StreamingResponse:
    """Raw signals as a downloadable CSV. One row per signal reading.

    Columns: source, captured_at (ISO8601), value. The agent's signals
    are the same numbers the scoring service consumes — exporting them
    lets readers verify the score for themselves."""
    agent_id = await reader.get_agent_id(slug)
    if agent_id is None:
        raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
    since = _window_to_since(window)
    series = await reader.signals_for_agent(
        agent_id=agent_id, sources=None, since=since, limit=10_000
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["source", "captured_at", "value"])
    for s in series:
        for p in s["points"]:
            writer.writerow(
                [s["source"], p["captured_at"].isoformat(), p["value"]]
            )
    buf.seek(0)
    headers = {
        "Content-Disposition": f'attachment; filename="{slug}-signals-{window}.csv"',
    }
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv", headers=headers
    )


@router.get("/{slug}/similar", response_model=list[SimilarAgent])
async def get_similar_agents(
    reader: ReaderDep,
    slug: str,
    limit: int = Query(10, ge=1, le=50),
) -> list[SimilarAgent]:
    agent_id = await reader.get_agent_id(slug)
    if agent_id is None:
        raise HTTPException(status_code=404, detail=f"agent {slug!r} not found")
    rows = await reader.similar_agents(agent_id=agent_id, limit=limit)
    return [SimilarAgent(**r) for r in rows]


def _window_to_since(window: str) -> datetime:
    deltas = {
        "1h": timedelta(hours=1),
        "1d": timedelta(days=1),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
        "90d": timedelta(days=90),
    }
    if window == "all":
        return datetime(1970, 1, 1, tzinfo=UTC)
    return datetime.now(UTC) - deltas.get(window, timedelta(days=30))
