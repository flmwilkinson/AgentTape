"""/search endpoint — facet + vibe (embedding) search."""
from __future__ import annotations

import os
from typing import Annotated, Any, cast

import httpx
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agenttape_api import queries, saved
from agenttape_api.deps import get_session
from agenttape_api.schemas import FacetCount, SearchHit, SearchResult

router = APIRouter(prefix="/search", tags=["search"])


@router.get("/suggest")
async def search_suggest(
    session: Annotated[AsyncSession, Depends(get_session)],
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(8, ge=1, le=20),
) -> list[dict[str, Any]]:
    """Fast prefix-prioritised autocomplete. Returns name+slug+kind only."""
    if copy := saved.site():
        return copy.suggest(q=q, limit=limit)
    return await queries.search_suggest(session, q=q, limit=limit)


@router.get("", response_model=SearchResult)
async def search(
    session: Annotated[AsyncSession, Depends(get_session)],
    q: str = Query(..., min_length=1, max_length=200),
    mode: str = Query("text", pattern="^(text|vibe)$"),
    limit: int = Query(20, ge=1, le=100),
    tag_kind: str | None = Query(None, max_length=64),
    tag_value: str | None = Query(None, max_length=128),
) -> SearchResult:
    # Vibe search uses a vector index that doesn't currently know about
    # tags, so when a facet is selected we fall back to text mode so
    # the filter still applies. This also matches what users actually
    # want — pairing semantic search with strict tag filters tends to
    # disappoint either way.
    embedding = await _embed(q) if mode == "vibe" and not (tag_kind and tag_value) else None
    if copy := saved.site():
        hits = (
            copy.vibe_search(embedding=embedding, limit=limit)
            if embedding is not None
            else copy.text_search(q=q, limit=limit, tag_kind=tag_kind, tag_value=tag_value)
        )
        facets = copy.facets()
    else:
        hits = (
            await queries.vibe_search(session, embedding=embedding, limit=limit)
            if embedding is not None
            else await queries.text_search(
                session, q=q, limit=limit, tag_kind=tag_kind, tag_value=tag_value
            )
        )
        facets = await queries.facet_counts(session)
    return SearchResult(
        hits=[SearchHit(**h) for h in hits],
        facets=cast(
            "dict[str, list[FacetCount]]",
            {k: [{"value": v["value"], "count": v["count"]} for v in vs] for k, vs in facets.items()},
        ),
    )


async def _embed(query: str) -> list[float] | None:
    """Best-effort Voyage AI call. Returns None when no API key is set."""
    api_key = os.environ.get("VOYAGE_API_KEY")
    if not api_key:
        return None
    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            r = await http.post(
                "https://api.voyageai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"input": [query[:4000]], "model": "voyage-3"},
            )
            r.raise_for_status()
            vec: list[float] = r.json()["data"][0]["embedding"]
            if len(vec) < 1536:
                vec = vec + [0.0] * (1536 - len(vec))
            return vec[:1536]
    except Exception:  # noqa: BLE001
        return None
