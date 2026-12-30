"""/tags — taxonomy endpoint with counts."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from agenttape_api.reader import ReaderDep

router = APIRouter(prefix="/tags", tags=["tags"])


class TagWithCount(BaseModel):
    kind: str
    value: str
    display_name: str
    count: int


@router.get("", response_model=list[TagWithCount])
async def list_tags(
    reader: ReaderDep,
) -> list[TagWithCount]:
    rows = await reader.list_tags()
    return [TagWithCount(**r) for r in rows]
