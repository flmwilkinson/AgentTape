"""/movers endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Query

from agenttape_api.reader import ReaderDep
from agenttape_api.schemas import MoverOut

router = APIRouter(prefix="/movers", tags=["movers"])


@router.get("", response_model=list[MoverOut])
async def get_movers(
    reader: ReaderDep,
    window: str = Query("1d", pattern="^(1h|1d|7d|30d)$"),
    limit: int = Query(50, ge=1, le=200),
    capability: str | None = Query(None, max_length=64),
    deployment: str | None = Query(None, max_length=64),
    entity_kind: str | None = Query(
        None, pattern="^(application|foundation_model|framework|mcp_server)$"
    ),
    direction: str | None = Query(None, pattern="^(up|down)$"),
) -> list[MoverOut]:
    rows = await reader.movers(
        window=window,
        limit=limit,
        capability=capability,
        deployment=deployment,
        entity_kind=entity_kind,
        direction=direction,
    )
    return [MoverOut(**r) for r in rows]
