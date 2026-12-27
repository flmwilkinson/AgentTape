"""Finds wait in Redis and reach the database in one go."""
from __future__ import annotations

import pytest
from discovery import cycle
from discovery.enums import DiscoverySource
from discovery.scouts.base import Candidate, insert_candidates
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_reset_data")]


class MemoryRedis:
    def __init__(self) -> None:
        self.data: dict = {}

    async def set(self, k, v):
        self.data[k] = v

    async def hset(self, k, mapping):
        self.data.setdefault(k, {}).update(mapping)

    async def hgetall(self, k):
        return dict(self.data.get(k, {}))

    async def hdel(self, k, *fields):
        for f in fields:
            self.data[k].pop(f, None)


def _find(n: int) -> Candidate:
    # A name with the separator in it, as some sources have.
    return Candidate(DiscoverySource.GITHUB, f"owner/repo|{n}", {"name": f"r{n}", "n": n})


async def test_finds_are_stored_once_and_reviewed(session, settings_with_db, monkeypatch):
    async def promoter(_session):
        return {"admitted": 0}

    monkeypatch.setattr(cycle, "run_promoter", promoter)
    r = MemoryRedis()
    await cycle.add_candidates(r, [_find(1), _find(2)])
    await cycle.add_candidates(r, [_find(2), _find(3)])
    out = await cycle.run_cycle(r)
    assert (out["found"], out["new"]) == (3, 3)
    assert r.data[cycle.CANDIDATES] == {}
    assert r.data["cycle:promoted"]
    ids = await session.execute(text("SELECT source_id FROM discovery_candidates"))
    assert sorted(x[0] for x in ids) == ["owner/repo|1", "owner/repo|2", "owner/repo|3"]


async def test_seeing_a_candidate_again_is_not_new(session, settings_with_db):
    assert await insert_candidates(session, [_find(1), _find(1)]) == 1
    assert await insert_candidates(session, [_find(1), _find(2)]) == 1
