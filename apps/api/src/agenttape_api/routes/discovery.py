"""/discovery/recent — the launch-wire view of newly-admitted agents."""
from __future__ import annotations

from fastapi import APIRouter, Query

from agenttape_api.reader import ReaderDep
from agenttape_api.schemas import AgentSummary

router = APIRouter(prefix="/discovery", tags=["discovery"])


@router.get("/recent", response_model=list[AgentSummary])
async def recent_admissions(
    reader: ReaderDep,
    limit: int = Query(50, ge=1, le=200),
    entity_kind: str | None = Query(
        None, pattern="^(application|foundation_model)$"
    ),
) -> list[AgentSummary]:
    rows = await reader.recent_admissions(
        limit=limit, entity_kind=entity_kind
    )
    return [AgentSummary(**r) for r in rows]
