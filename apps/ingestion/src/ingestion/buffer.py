"""What ingestion keeps in Redis between database updates.

Collecting runs all day and never touches the database: it reads the
agent list from here and leaves its readings here. ``update.run_update``
takes them out in one go.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow
from ingestion.write import SignalReading

READINGS = "pending:signals"
WRITING = "pending:signals:writing"
AGENTS = "cycle:agents"


async def add_readings(redis_client: Any, readings: Sequence[SignalReading]) -> None:
    """Keep the newest reading per agent and source until the next update."""
    fields = {
        f"{r.agent_id}|{r.source.value}": json.dumps([r.value, r.captured_at.isoformat()])
        for r in readings
    }
    if fields:
        await redis_client.hset(READINGS, mapping=fields)


async def take_readings(redis_client: Any) -> list[SignalReading]:
    """Move waiting readings aside and return them.

    They stay in ``WRITING`` until ``readings_written``, so a failed write
    is retried by the next update.
    """
    waiting = await redis_client.hgetall(READINGS)
    if waiting:
        await redis_client.hset(WRITING, mapping=waiting)
        # A collector may have left newer readings meanwhile; keep those.
        newer = {
            name: value
            for name, value in (await redis_client.hgetall(READINGS)).items()
            if waiting.get(name) != value
        }
        done = [name for name in waiting if name not in newer]
        if done:
            await redis_client.hdel(READINGS, *done)
    out: list[SignalReading] = []
    for name, value in (await redis_client.hgetall(WRITING)).items():
        agent_id, source = name.split("|", 1)
        number, captured_at = json.loads(value)
        out.append(
            SignalReading(
                UUID(agent_id),
                SignalSource(source),
                number,
                datetime.fromisoformat(captured_at),
            )
        )
    return out


async def readings_written(redis_client: Any) -> None:
    await redis_client.delete(WRITING)


async def save_agents(redis_client: Any, agents: Sequence[AgentRow]) -> None:
    await redis_client.set(AGENTS, json.dumps([asdict(a) for a in agents], default=str))


async def saved_agents(redis_client: Any) -> list[AgentRow]:
    raw = await redis_client.get(AGENTS)
    if not raw:
        return []
    return [AgentRow(**{**a, "id": UUID(a["id"])}) for a in json.loads(raw)]
