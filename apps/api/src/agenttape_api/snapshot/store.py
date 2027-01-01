"""Redis keys and encoding for the read data."""
from __future__ import annotations

import json
import zlib
from datetime import datetime
from typing import Any
from uuid import UUID

# Everything needed for lists, search and overview pages, in one value,
# so readers switch from one build to the next atomically.
CORE = "rm:core"
VERSION = "rm:version"
STATE = "rm:state"
EMBEDDINGS = "rm:embeddings"

# Per-agent series, one hash field per agent id. RECENT is every point
# of the last RECENT_DAYS; DAILY is one point a day before that.
RECENT_SCORES = "rm:scores"
RECENT_SIGNALS = "rm:signals"
DAILY_SCORES = "rm:daily:scores"
DAILY_SIGNALS = "rm:daily:signals"
BENCHMARKS = "rm:benchmarks"
RECENT_DAYS = 31

# Written by the scoring service, plain JSON (scoring/breakdown.py).
BREAKDOWN = "score:breakdown"

# First frames for the realtime service (plain JSON text).
RT_EVENTS = "rm:rt:events"
RT_AGENTS = "rm:rt:agents"
RT_INDEXES = "rm:rt:indexes"

# Order of the values in a score point, after its timestamp.
SCORE_COLUMNS = ("agent_score", "adoption", "quality", "momentum", "community", "efficiency")


def _default(o: Any) -> Any:
    if isinstance(o, datetime):
        return o.isoformat()
    if isinstance(o, UUID):
        return str(o)
    raise TypeError(f"not serialisable: {type(o)}")


def to_json(value: Any) -> str:
    return json.dumps(value, default=_default, separators=(",", ":"))


def pack(value: Any) -> bytes:
    return zlib.compress(to_json(value).encode(), 6)


def unpack(raw: bytes | None) -> Any:
    return None if raw is None else json.loads(zlib.decompress(raw))
