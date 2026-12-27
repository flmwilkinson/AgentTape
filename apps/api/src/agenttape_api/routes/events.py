"""/events — paginated firehose for journalists."""
from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agenttape_api import queries, saved
from agenttape_api.deps import get_session
from agenttape_api.schemas import EventOut, Page

router = APIRouter(prefix="/events", tags=["events"])


@router.get("", response_model=Page[EventOut])
async def list_events(
    session: Annotated[AsyncSession, Depends(get_session)],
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
    if copy := saved.site():
        # The newest saved.EVENTS_KEPT events, not the full 30 days.
        items, total = copy.events(kind=kind, limit=limit, offset=offset)
    else:
        items, total = await queries.list_events(
            session, kind=kind, limit=limit, offset=offset
        )
    return Page[EventOut](items=cast("list[EventOut]", items), total=total, limit=limit, offset=offset)
