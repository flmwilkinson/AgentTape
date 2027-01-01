"""Benchmark leaderboards.

Each entry in ``SITES`` is treated as one benchmark in its own right.
Per slow-tier tick, we fetch each page, read the "Score" column of the
row named after the agent, and emit two things per agent:

1. A row in ``benchmark_results`` keyed by
   ``(agent_id, benchmark_id, captured_at)``. This is what the scoring
   pillar formula reads from — ``_agent_benchmark_score`` normalises
   each per-benchmark score against the benchmark's ``max_score`` and
   averages them, so the Quality pillar gets a per-sector-aware
   number rather than a flat max.
2. A ``BENCHMARK_SCORE`` signal whose value is the mean of this tick's
   normalised per-benchmark scores for that agent. Keeps the
   change/spike machinery on the ``signals`` table working
   (dedupe, redis publish, spike events), and means historical
   queries against ``signals`` keep producing a sensible "overall
   benchmark health" number per agent.

Per-site try/except is preserved — one bad layout can't brick the run.

History
-------
The previous ingestor took the **max** across every benchmark page and
wrote a single per-tick ``BENCHMARK_SCORE`` signal. That collapsed
sector resolution: a coding agent's irrelevant GAIA score could
mask its LiveCodeBench score. The ``benchmark_results`` table was
already in the schema but nothing wrote to it, so the scoring code's
``_agent_benchmark_score`` was reading from an empty table and
silently returning None for every agent's Quality pillar
contribution from benchmarks.

The first three entries (galileo, hal, llm-stats homepage) are kept
as ``category="aggregator"``. They scrape multiple benchmarks on one
page so the score there is "best score this agent had visible on
that aggregator" — a useful floor signal, not authoritative per
benchmark.

The remaining entries are per-benchmark llm-stats subpages. Each is
its own row in ``benchmarks`` with ``max_score=100`` (llm-stats
publishes percentages). Adding new per-benchmark URLs from llm-stats
is a one-line change here — the schema and the scoring code already
handle it.

AstaBench (allenai.github.io/asta-bench/) and Steel WebVoyager
(steel.dev/webvoyager) were here previously but both URLs 404 as
of 2026-05. Dropped from the seed list rather than chase moved
pages — when we find replacements with stable URLs we'll re-add
them. Adding a dead URL just prints a warning and skips, so
there's no functional damage either way, but the log noise was
obscuring the real failures.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar, cast
from uuid import UUID

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading
from ingestion.sources.name_tokens import (
    search_phrase,
    search_tokens,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BenchmarkSite:
    """One scrapable benchmark leaderboard.

    ``slug`` doubles as the row's ``benchmarks.name`` — uniqueness on
    that column is what makes the upsert path idempotent across runs.
    ``max_score`` is the value a perfect score on this benchmark
    would take in the page text; 100 for the standard percentage
    leaderboards. Used to normalise scores before averaging across
    benchmarks in the scoring pillar.
    """

    slug: str
    display_name: str
    url: str
    category: str
    max_score: float = 100.0


SITES: list[BenchmarkSite] = [
    # Aggregator homepage entries (galileo-agent-leaderboard,
    # hal-princeton, llm-stats-overview) were removed after Phase 2.
    # They were extracting noise numbers — rank cells, table-of-
    # contents counts, navigation chips — that don't represent any
    # particular benchmark and dragged Quality averages down for
    # well-covered models. Verified in prod: Claude Opus 4.7 had
    # llm-stats-overview=7.22 averaged into its Quality alongside
    # gpqa=91, ifbench=59, etc., pulling its Quality from ~85 down
    # to 60. The AA API covers the same benchmarks per-model now,
    # so the aggregator floor is no longer worth the noise.
    #
    # Per-benchmark llm-stats subpages — Phase 1 of the benchmarks
    # plan. Each is server-rendered enough that BeautifulSoup picks
    # up model name + score on the same row. If llm-stats reorganises
    # we lose these silently (per-site try/except in fetch). The
    # AA API ingestor provides redundant coverage for the same
    # benchmarks now, so a layout change on llm-stats degrades but
    # doesn't kill flagship Quality.
    #
    # Deliberate omissions: ``swe-bench-verified`` and ``mmlu-pro``
    # are already covered by FMLeaderboardsIngestor via canonical JSON
    # APIs (swe-bench.github.io master + TIGER-Lab HF dataset). The
    # canonical sources are higher fidelity than the llm-stats
    # aggregator, so we don't duplicate them here — fm_leaderboards
    # owns those two benchmark slugs. Add to ``LEADERBOARDS`` in
    # fm_leaderboards.py if you find a canonical JSON URL for any of
    # the benchmarks below — preferred over HTML scraping.
    BenchmarkSite(
        "gpqa-diamond",
        "GPQA Diamond",
        "https://llm-stats.com/benchmarks/gpqa",
        category="reasoning",
    ),
    BenchmarkSite(
        "aime-2025",
        "AIME 2025",
        "https://llm-stats.com/benchmarks/aime-2025",
        category="math",
    ),
    BenchmarkSite(
        "math",
        "MATH",
        "https://llm-stats.com/benchmarks/math",
        category="math",
    ),
    BenchmarkSite(
        "humaneval",
        "HumanEval",
        "https://llm-stats.com/benchmarks/humaneval",
        category="coding",
    ),
    BenchmarkSite(
        "livecodebench",
        "LiveCodeBench",
        "https://llm-stats.com/benchmarks/livecodebench",
        category="coding",
    ),
    BenchmarkSite(
        "mmmu",
        "MMMU",
        "https://llm-stats.com/benchmarks/mmmu",
        category="vision",
    ),
]


@dataclass(frozen=True)
class _PerBenchmarkHit:
    agent_id: UUID
    site: BenchmarkSite
    score: float
    captured_at: datetime


class BenchmarksIngestor(Ingestor):
    name: ClassVar[str] = "benchmarks"
    source: ClassVar[SignalSource] = SignalSource.BENCHMARK_SCORE
    tier: ClassVar[str] = "slow"
    needs_database: ClassVar[bool] = True

    # Populated by ``fetch`` each tick, consumed by ``run`` to write
    # the per-benchmark rows. Kept as instance state rather than a
    # return-value extension so the base ``Ingestor`` contract stays
    # unchanged (one method, one shape).
    _per_benchmark: list[_PerBenchmarkHit]

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        # One HTML fetch per site, cached implicitly by today's tick.
        htmls: list[tuple[BenchmarkSite, str]] = []
        for site in SITES:
            html = await _fetch_html(self._http, site.url)
            if html is not None:
                htmls.append((site, html))
        # CPU-bound from here on: keep it off the event loop so the
        # other slow-tier ingestors' DB connections stay serviced.
        return await asyncio.to_thread(self._match, agents, htmls)

    def _match(
        self,
        agents: list[AgentRow],
        htmls: list[tuple[BenchmarkSite, str]],
    ) -> list[SignalReading]:
        pages = [(site, _page_rows(html)) for site, html in htmls]
        captured = datetime.now(UTC)
        self._per_benchmark = []
        out: list[SignalReading] = []
        for a in agents:
            per_agent: list[tuple[BenchmarkSite, float]] = []
            for site, rows in pages:
                score = _score_for_agent_in_rows(a, rows)
                if score is None:
                    continue
                self._per_benchmark.append(
                    _PerBenchmarkHit(a.id, site, score, captured)
                )
                per_agent.append((site, score))
            if not per_agent:
                continue
            # Normalise against each benchmark's max_score before
            # averaging — matches what ``_agent_benchmark_score`` does
            # at pillar-compute time, so the per-tick signal and the
            # cross-tick query stay numerically consistent.
            normalised = [
                min(100.0, max(0.0, s / site.max_score * 100.0))
                for site, s in per_agent
            ]
            out.append(
                SignalReading(
                    agent_id=a.id,
                    source=SignalSource.BENCHMARK_SCORE,
                    value=sum(normalised) / len(normalised),
                    captured_at=captured,
                )
            )
        return out

    async def run(
        self, session: AsyncSession, agents: list[AgentRow], redis_client: Any
    ) -> dict[str, int]:
        # Standard path first: queues BENCHMARK_SCORE signals, which the
        # window stores right after this. ``fetch`` (called from inside
        # ``collect``) populates ``self._per_benchmark`` as a side effect.
        result = await self.collect(agents, redis_client)

        per = getattr(self, "_per_benchmark", [])
        if not per:
            return result

        # Upsert ``benchmarks`` rows for each site we got a hit on
        # this tick. Lazy upsert avoids a seed migration every time a
        # new BenchmarkSite is added.
        benchmark_ids: dict[str, UUID] = {}
        for site in {hit.site for hit in per}:
            benchmark_ids[site.slug] = await _upsert_benchmark(session, site)

        written = 0
        deduped = 0
        for hit in per:
            bid = benchmark_ids[hit.site.slug]
            prior = await _last_benchmark_score(session, hit.agent_id, bid)
            if prior is not None and prior == hit.score:
                deduped += 1
                continue
            # Composite PK is (agent_id, benchmark_id, captured_at).
            # ON CONFLICT covers the rare case of two ingestion runs
            # firing in the same second (e.g. retry after partial
            # failure) — we just overwrite with the latest scrape.
            await session.execute(
                text(
                    """
                    INSERT INTO benchmark_results
                        (agent_id, benchmark_id, captured_at, score)
                    VALUES (:aid, :bid, :ts, :s)
                    ON CONFLICT (agent_id, benchmark_id, captured_at)
                        DO UPDATE SET score = EXCLUDED.score
                    """
                ),
                {
                    "aid": hit.agent_id,
                    "bid": bid,
                    "ts": hit.captured_at,
                    "s": hit.score,
                },
            )
            written += 1
        await session.commit()
        log.info(
            "benchmarks per-result: %d hits, %d written, %d deduped",
            len(per),
            written,
            deduped,
        )
        result["benchmark_results_written"] = written
        result["benchmark_results_deduped"] = deduped
        return result


async def _fetch_html(http: httpx.AsyncClient, url: str) -> str | None:
    try:
        r = await http.get(url)
    except Exception as e:  # noqa: BLE001
        log.warning("benchmark fetch %s: %s", url, e)
        return None
    if r.status_code != 200:
        log.warning("benchmark %s returned %d", url, r.status_code)
        return None
    return r.text


def _normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _score_for_agent_in_rows(a: AgentRow, rows: dict[str, float]) -> float | None:
    """The agent's own row. The whole name has to match: "GPT-5.2" must
    not pick up "GPT-5.2 Pro"."""
    for token in _identifying_tokens(a):
        score = rows.get(_normalize(token))
        if score is not None:
            return score
    return None


def _page_rows(html: str) -> dict[str, float]:
    """Parse a leaderboard page once into ``{normalised name: score}``.

    Columns are found by their headings, "Model" and "Score", and a table
    without both is skipped. This used to take the rightmost number in
    the row. When llm-stats added a "Cost" column in 2026 that number
    became the price, so GPT-6.3 Astra's GPQA was stored as 40 ($40 per
    million output tokens) instead of 96.6.
    """
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, float] = {}
    for table in soup.find_all("table"):
        rows = [r.find_all(["td", "th"]) for r in table.find_all("tr")]
        headings = [c.get_text(" ", strip=True).lower() for c in rows[0]] if rows else []
        if "model" not in headings or "score" not in headings:
            continue
        name_col, score_col = headings.index("model"), headings.index("score")
        for cells in rows[1:]:
            if len(cells) != len(headings):
                continue
            # The cell holds the model's name as a link, then its maker.
            name = cells[name_col].find("a") or cells[name_col]
            score = _parse_score(cells[score_col].get_text(" ", strip=True))
            key = _normalize(name.get_text(" ", strip=True))
            if key and score is not None:
                out.setdefault(key, score)
    if not out:
        log.warning("benchmark page has no readable Model/Score table")
    return out


def _parse_score(cell: str) -> float | None:
    """A score cell as 0-100. llm-stats writes 93.4% as "0.934"."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(%?)", cell)
    if m is None:
        return None
    value = float(m.group(1))
    if not m.group(2) and value <= 1.0:
        value *= 100.0
    return round(value, 6) if 0.0 < value <= 100.0 else None


def _identifying_tokens(a: AgentRow) -> list[str]:
    """Build a token list per agent. For FMs, defer to
    ``search_tokens`` which knows how to derive clean display names
    ("GPT-5") from the slug + facts. For applications, use the slug,
    repo last segment, and HF model ids — the existing logic.
    """
    if a.entity_kind == "foundation_model" or search_phrase(a):
        return search_tokens(a)
    tokens = [a.slug]
    if a.github_repo:
        last = a.github_repo.split("/")[-1]
        if len(last) >= 4:
            tokens.append(last)
    for hf_id in a.hf_model_ids or []:
        tokens.append(hf_id)
    return tokens


async def _upsert_benchmark(
    session: AsyncSession, site: BenchmarkSite
) -> UUID:
    """Return the ``benchmarks.id`` for this site, inserting if absent.

    Uniqueness is on ``benchmarks.name``, which we keep as the site's
    machine slug. The UPDATE branch refreshes ``source_url``,
    ``category``, ``max_score`` and ``last_scraped_at`` so editing
    ``SITES`` in code is enough to fix wrong metadata — no manual SQL.
    """
    r = await session.execute(
        text(
            """
            INSERT INTO benchmarks
                (id, name, source_url, category, max_score, last_scraped_at)
            VALUES
                (gen_random_uuid(), :n, :u, :c, :m, NOW())
            ON CONFLICT (name) DO UPDATE
              SET source_url = EXCLUDED.source_url,
                  category = EXCLUDED.category,
                  max_score = EXCLUDED.max_score,
                  last_scraped_at = NOW()
            RETURNING id
            """
        ),
        {
            "n": site.slug,
            "u": site.url,
            "c": site.category,
            "m": site.max_score,
        },
    )
    return cast(UUID, r.scalar_one())


async def _last_benchmark_score(
    session: AsyncSession, agent_id: UUID, benchmark_id: UUID
) -> float | None:
    r = await session.execute(
        text(
            """
            SELECT score FROM benchmark_results
            WHERE agent_id = :aid AND benchmark_id = :bid
            ORDER BY captured_at DESC LIMIT 1
            """
        ),
        {"aid": agent_id, "bid": benchmark_id},
    )
    row = r.first()
    return float(row[0]) if row else None
