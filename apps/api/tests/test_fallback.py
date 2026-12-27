"""In production a missing snapshot must never send visitors to the database."""
from __future__ import annotations

import pytest
from agenttape_api import main, reader
from fastapi import HTTPException


def _no_database():
    raise AssertionError("asked for a database session")


@pytest.mark.asyncio
async def test_no_snapshot_in_production_is_a_503_without_a_query(monkeypatch):
    monkeypatch.setenv("READ_FALLBACK_SQL", "off")
    monkeypatch.setattr(reader, "current_reader", lambda: None)
    monkeypatch.setattr(main, "current_reader", lambda: None)
    monkeypatch.setattr(reader, "session_factory", _no_database)
    monkeypatch.setattr(main, "session_factory", _no_database)
    with pytest.raises(HTTPException) as page:
        await anext(reader.get_reader())
    with pytest.raises(HTTPException) as probe:
        await main.ready()
    assert page.value.status_code == probe.value.status_code == 503
