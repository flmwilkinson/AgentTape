"""Where the API's answers come from.

Normally the read data in memory (``snapshot.model``), which never
touches the database. Before the first build (a new install, local
development, the tests) it is live SQL.
"""
from __future__ import annotations

import functools
import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import Depends, HTTPException
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from agenttape_api import queries
from agenttape_api.db.session import session_factory
from agenttape_api.snapshot.model import ModelReader, current_reader

log = logging.getLogger(__name__)


class SqlReader:
    """The functions in ``queries``, bound to a session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def __getattr__(self, name: str) -> Any:
        return functools.partial(getattr(queries, name), self._session)


async def get_reader() -> AsyncIterator[ModelReader | SqlReader]:
    reader = current_reader()
    if reader is not None:
        yield reader
        return
    try:
        async with session_factory()() as session:
            yield SqlReader(session)
    except (DBAPIError, OSError) as e:
        log.error("database unavailable and no snapshot yet: %s", e)
        raise HTTPException(status_code=503, detail="data is not available yet") from e


ReaderDep = Annotated[ModelReader | SqlReader, Depends(get_reader)]
