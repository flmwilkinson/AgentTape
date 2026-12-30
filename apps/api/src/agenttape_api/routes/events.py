"""/events — paginated firehose for journalists."""
from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Query

from agenttape_api.reader import ReaderDep
from agenttape_api.schemas import EventOut, Page

router = APIRouter(prefix="/events", tags=["events"])


@router.get("", response_model=Page[EventOut])
async def list_events(
    reader: ReaderDep,
    kind: str | None = Query(
        None,
        description=(
            "Filter by event kind: agent_admitted, score_changed, rank_changed, "
            "index_rebalanced, signal_spike, agent_flagged"
        ),
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Page[EventOut]:
    items, total = await reader.list_events(
        kind=kind, limit=limit, offset=offset
    )
    return Page[EventOut](items=cast("list[EventOut]", items), total=total, limit=limit, offset=offset)
