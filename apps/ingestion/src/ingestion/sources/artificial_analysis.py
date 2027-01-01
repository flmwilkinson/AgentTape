"""Artificial Analysis API — the canonical FM benchmark/cost/speed source.

Solves three problems at once that the scraping path couldn't:

1. **Coverage on newest flagships.** Anthropic / OpenAI / Google
   publish scores in prose on Vellum / MindStudio / PADISO blogs.
   We can't scrape prose. Artificial Analysis ingests those scores
   into structured JSON and republishes via their public API. Opus
   4.7, GPT-5.5, Gemini 3.1 Pro all appear with every canonical
   Intelligence Index component populated.

2. **Cost + Speed signals.** The same response carries
   ``price_1m_input_tokens``, ``price_1m_output_tokens``, and
   ``median_output_tokens_per_second`` — which feed the new
   Efficiency pillar without needing a second integration.

3. **Stable identifiers.** Each model has ``id``, ``slug`` and
   ``model_creator.slug``. We build a canonical match key
   ``{creator_slug}-{model_slug}`` that lines up exactly with our
   agent slugs (e.g. ``anthropic-claude-opus-4-7``), so the matching
   nightmare with leaderboard name variants is gone.

Output split:

- **Per-benchmark scores** (gpqa, mmlu_pro, math_500, aime,
  livecodebench, hle, terminal_bench_hard, scicode, etc.) →
  ``benchmark_results`` rows under existing benchmark slugs where
  they map cleanly, new slugs for AA-only entries.

- **Intelligence Index composite** → its own benchmark row
  ``aa-intelligence-index`` so Quality picks it up alongside other
  benchmarks. Doesn't replace lmarena / swe-bench — joins them.

- **Cost** is no longer written here: ``OPENROUTER_PRICE_BLENDED``
  now comes from OpenRouter directly (``openrouter_pricing.py``),
  which covers every listed model.

- **Speed** → ``OUTPUT_TOKENS_PER_SECOND`` signal.

- **Cost per task** → ``AA_COST_PER_TASK`` signal: what AA paid, in
  USD, to run the model through one Intelligence Index task, reasoning
  tokens included. Per-token price misleads for reasoning models — a
  cheap-per-token model that thinks for 10x as long costs more per
  answer — so Efficiency prefers this over the per-token blend.

API: AA retired ``/api/v2/data/llms/models`` on 4 Nov 2026 (410 Gone);
the language models now live at ``/api/v2/language/models`` (paid
tier) and ``/api/v2/language/models/free``, paginated, with the speed
block moved to ``performance_v3`` and no ``model_creator.slug``.

Attribution required per AA's terms: methodology page links to
artificialanalysis.ai/methodology/intelligence-benchmarking.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, ClassVar, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ingestion.enums import SignalSource
from ingestion.sources.base import AgentRow, Ingestor, SignalReading

log = logging.getLogger(__name__)


AA_BASE = "https://artificialanalysis.ai/api/v2/language/models"
# Paid tier first: it's a superset of the free one. A free key gets
# 401/403 there and falls through to /free.
AA_ENDPOINTS = (AA_BASE, f"{AA_BASE}/free")
# Stored as benchmarks.source_url; the methodology page is the stable
# public reference (AA's terms ask for attribution).
AA_SOURCE_URL = "https://artificialanalysis.ai/methodology/intelligence-benchmarking"
# Pages are 200 models (the API's fixed size); 25 is 5,000 models.
AA_MAX_PAGES = 25


# AA response field → (our ``benchmarks.name`` slug, category). When
# the slug already exists (e.g. gpqa-diamond, mmlu-pro), AA's value
# overwrites on the next tick — AA's coverage is generally more
# comprehensive than what we scrape directly.
#
# Field names track the live v2 payload. AA renamed several of them
# (humanitys_last_exam → hle, terminal_bench_hard → terminalbench_hard,
# tau2_bench_telecom → tau2, aa_lcr → lcr), and the stale names read
# None silently — HLE alone is reported for ~630 models.
BENCHMARK_FIELD_MAP: dict[str, tuple[str, str]] = {
    "evaluations.artificial_analysis_intelligence_index": (
        "aa-intelligence-index", "reasoning",
    ),
    "evaluations.artificial_analysis_coding_index": (
        "aa-coding-index", "coding",
    ),
    "evaluations.artificial_analysis_math_index": (
        "aa-math-index", "math",
    ),
    "evaluations.mmlu_pro": ("mmlu-pro", "reasoning"),
    "evaluations.gpqa": ("gpqa-diamond", "reasoning"),
    "evaluations.math_500": ("math-500", "math"),
    "evaluations.aime": ("aime-2024", "math"),
    "evaluations.aime_25": ("aime-2025", "math"),
    "evaluations.livecodebench": ("livecodebench", "coding"),
    "evaluations.scicode": ("scicode", "reasoning"),
    "evaluations.hle": ("hle", "reasoning"),
    "evaluations.terminalbench_hard": ("terminal-bench-hard", "agentic"),
    "evaluations.terminalbench_v2_1": ("terminal-bench-2-1", "agentic"),
    "evaluations.tau2": ("tau2-bench-telecom", "agentic"),
    "evaluations.tau_banking": ("tau-banking", "agentic"),
    "evaluations.ifbench": ("ifbench", "reasoning"),
    "evaluations.lcr": ("aa-lcr", "reasoning"),
    # /language/models names (Nov 2026). Old and new names both stay
    # mapped: AA has renamed fields before and the stale name reads
    # None silently. When both appear they carry the same number.
    "evaluations.artificial_analysis_agentic_index": (
        "aa-agentic-index", "agentic",
    ),
    "evaluations.gpqa_diamond": ("gpqa-diamond", "reasoning"),
    "evaluations.hle_diamond": ("hle-diamond", "reasoning"),
    "evaluations.aa_lcr": ("aa-lcr", "reasoning"),
    "evaluations.tau2_telecom": ("tau2-bench-telecom", "agentic"),
    "evaluations.terminalbench_v4_1": ("terminal-bench-4-1", "agentic"),
    "evaluations.frontiercode_v2_0": ("frontiercode-2-0", "coding"),
}

# Composite indices are published on 0–100; every other evaluation is
# a 0–1 fraction. Explicit per field — the old "≤ 1.5 means fraction"
# guess turned a low index score (e.g. coding index 1.0) into 100.
_PERCENT_SCALE_FIELDS = {
    "evaluations.artificial_analysis_intelligence_index",
    "evaluations.artificial_analysis_coding_index",
    "evaluations.artificial_analysis_math_index",
    "evaluations.artificial_analysis_agentic_index",
}

# Speed moved under performance_v3 (mean, not median); the old blocks
# read null from 10 Dec 2026. First non-null wins.
SPEED_FIELDS = (
    "performance_v3.mean_output_tokens_per_second",
    "performance.median_output_tokens_per_second",
    "median_output_tokens_per_second",
)
COST_PER_TASK_FIELD = (
    "artificial_analysis_intelligence_index_cost.cost_per_task.total_cost"
)


def _to_percent(field: str, value: Any) -> float | None:
    """Normalise one AA evaluation to 0–100, or None to skip it.

    Zero is skipped: AA reports 0 for evaluations it hasn't run on a
    model yet, and writing it would rank the model last.
    """
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if score <= 0:
        return None
    if field not in _PERCENT_SCALE_FIELDS:
        # Cap at 100: pass@k style fields can exceed 1.0.
        score = min(score * 100.0, 100.0)
    if score > 100.0:
        return None
    # Columns are numeric(20, 6); round so the dedupe comparison
    # against the stored prior sees 96.3, not 96.30000000000001.
    return round(score, 6)


# AA creator → our agent-slug prefix(es). Our FM slugs come from
# OpenRouter display names ("Z.ai: GLM 5" → z-ai-glm-5), which name
# several creators differently from AA. Keys cover both the old
# ``model_creator.slug`` values and slugs of the display names the
# new API returns instead.
_CREATOR_ALIASES: dict[str, tuple[str, ...]] = {
    "alibaba": ("qwen",),
    "zai": ("z-ai",),
    "kimi": ("moonshotai",),
    "moonshot-ai": ("moonshotai",),
    "aws": ("amazon",),
    "amazon-web-services": ("amazon",),
    "nous-research": ("nous", "nousresearch"),
    "ai2": ("allenai",),
    "allen-institute-for-ai": ("allenai",),
    "bytedance_seed": ("bytedance-seed",),
    "bytedance": ("bytedance", "bytedance-seed"),
    "xai": ("xai", "spacexai"),
    "spacexai": ("spacexai", "xai"),
    "mistral": ("mistral", "mistralai"),
    "mistral-ai": ("mistral", "mistralai"),
    "liquid-ai": ("liquidai", "liquid"),
}

# AA lists reasoning-effort variants as separate models ("-xhigh",
# "-high", ...). Strongest first: when AA has no un-suffixed entry for
# a model, the strongest effort stands in for it.
_EFFORTS = ("max", "xhigh", "high", "medium", "low", "minimal")
_EFFORT_SUFFIX = re.compile(r"-(" + "|".join(_EFFORTS) + r")$")
_NONALNUM = re.compile(r"[^a-z0-9]+")
# "mistral-5-0-flash" is OpenRouter's "mistral-5-flash".
_POINT_ZERO = re.compile(r"-(\d+)-0(?=-|$)")


def _slugify(value: str) -> str:
    return _NONALNUM.sub("-", value.lower()).strip("-")


def creator_keys(m: dict[str, Any]) -> list[str]:
    """Candidate creator slugs for an AA record.

    The retired API had ``model_creator.slug``; the new one only has
    ``name`` ("Z AI", "Moonshot AI"). Returns the slug if present, the
    slugified name, and the name with separators dropped
    ("mistral-ai" → "mistralai"), in that order, de-duplicated.
    """
    creator = m.get("model_creator") or {}
    if not isinstance(creator, dict):
        return []
    out: list[str] = []
    for raw in (creator.get("slug"), creator.get("name")):
        if not isinstance(raw, str) or not raw.strip():
            continue
        slug = _slugify(raw)
        for key in (raw.strip().lower(), slug, slug.replace("-", "")):
            if key and key not in out:
                out.append(key)
    return out


def _prefixes(m: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in creator_keys(m):
        for prefix in _CREATOR_ALIASES.get(key, (key,)):
            if prefix not in out:
                out.append(prefix)
    return out


def _agent_keys(m: dict[str, Any], model_slug: str) -> list[str]:
    """Agent slugs that would be this model, likeliest first."""
    keys: list[str] = []
    for slug in dict.fromkeys((model_slug, _POINT_ZERO.sub(r"-\1", model_slug))):
        for prefix in _prefixes(m):
            keys += (f"{prefix}-{slug}", f"{prefix}-{slug}-preview")
            if slug.startswith(f"{prefix}-"):
                keys.append(slug)  # AA already says "amazon-ergo"
    return keys


def match_models(
    models: list[dict[str, Any]], agent_slugs: dict[str, UUID]
) -> dict[UUID, dict[str, Any]]:
    """Map each matchable agent to the AA model record that describes it.

    Tries ``{creator}-{slug}`` with creator aliases, then the same with
    ``-preview`` appended (OpenRouter keeps "Preview" in names AA drops),
    then the other spellings in ``_agent_keys``.
    If no creator prefix fits, falls back to the one agent whose slug
    ends in ``-{slug}``, so a creator renamed on either side doesn't
    drop the model — only when exactly one agent matches.
    An effort-suffixed AA entry is used only when AA has no plain entry
    for that model, and the strongest effort wins.
    """
    records = [m for m in models if isinstance(m, dict)]
    plain_slugs = {(m.get("slug") or "").lower() for m in records}
    best: dict[UUID, tuple[int, int, dict[str, Any]]] = {}

    def offer(aid: UUID, fit: int, rank: int, m: dict[str, Any]) -> None:
        # Lower is better: a creator-prefixed match beats a suffix
        # match, then a plain entry beats any effort variant.
        if aid not in best or (fit, rank) < best[aid][:2]:
            best[aid] = (fit, rank, m)

    for m in records:
        model_slug = (m.get("slug") or "").lower()
        if not model_slug:
            continue
        rank = -1  # exact entries beat any effort variant
        effort = _EFFORT_SUFFIX.search(model_slug)
        if effort and any(k in agent_slugs for k in _agent_keys(m, model_slug)):
            effort = None  # part of the name: "Qwen4 Max"
        if effort:
            base = model_slug[: effort.start()]
            if base in plain_slugs:
                continue  # AA has the plain model; ignore its variants
            model_slug = base
            rank = _EFFORTS.index(effort.group(1))
        named = next((k for k in _agent_keys(m, model_slug) if k in agent_slugs), None)
        if named is not None:
            offer(agent_slugs[named], 0, rank, m)
            continue
        if len(model_slug) < 5:
            continue
        tails = (f"-{model_slug}", f"-{model_slug}-preview")
        hits = {aid for slug, aid in agent_slugs.items() if slug.endswith(tails)}
        if len(hits) == 1:
            offer(hits.pop(), 1, rank, m)
    return {aid: m for aid, (_, _, m) in best.items()}


def _first_number(m: dict[str, Any], paths: tuple[str, ...]) -> float | None:
    """First positive numeric value among ``paths``, rounded for dedupe."""
    for path in paths:
        raw = _dig(m, path)
        if raw is None:
            continue
        try:
            value = round(float(raw), 6)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return None


async def fetch_models(
    http: Any, api_key: str
) -> tuple[list[dict[str, Any]], str] | None:
    """All AA language models, paging until ``has_more`` is false.

    Returns ``(models, endpoint)`` or None if no endpoint answered.
    401/402/403 on the paid endpoint moves on to the free one; any
    other failure stops (a 5xx on /free won't be fixed by retrying).
    """
    headers = {"x-api-key": api_key}
    for url in AA_ENDPOINTS:
        models: list[dict[str, Any]] = []
        denied = False
        for page in range(1, AA_MAX_PAGES + 1):
            try:
                r = await http.get(
                    url,
                    headers=headers,
                    params={"page": page},
                    timeout=60.0,
                )
            except Exception as e:  # noqa: BLE001
                log.warning("artificial_analysis fetch %s failed: %s", url, e)
                return None
            if r.status_code in (401, 402, 403) and page == 1:
                log.info("artificial_analysis: %s returned %d", url, r.status_code)
                denied = True
                break
            if r.status_code != 200:
                log.warning("artificial_analysis %s returned %d", url, r.status_code)
                return (models, url) if models else None
            try:
                data = r.json()
            except (ValueError, json.JSONDecodeError):
                log.warning("artificial_analysis: non-JSON response")
                return (models, url) if models else None
            rows = data.get("data") if isinstance(data, dict) else data
            if not isinstance(rows, list):
                log.warning("artificial_analysis: unexpected payload shape")
                return (models, url) if models else None
            models.extend(m for m in rows if isinstance(m, dict))
            more = (data.get("pagination") or {}).get("has_more") if isinstance(
                data, dict
            ) else False
            if not more or not rows:
                break
        if denied:
            continue
        return models, url
    return None


class ArtificialAnalysisIngestor(Ingestor):
    """Pulls AA's per-model JSON, fans out to benchmark_results +
    Efficiency signals.

    Overrides ``run`` because we write to two tables (signals and
    benchmark_results) like ``FMLeaderboardsIngestor`` does. Same
    upsert + dedupe pattern.
    """

    name: ClassVar[str] = "artificial_analysis"
    source: ClassVar[SignalSource] = SignalSource.BENCHMARK_SCORE
    tier: ClassVar[str] = "slow"
    needs_database: ClassVar[bool] = True

    async def fetch(self, agents: list[AgentRow]) -> list[SignalReading]:
        # Not used — we override run() to fan out across signals +
        # benchmark_results in one pass.
        return []

    async def run(
        self,
        session: AsyncSession,
        agents: list[AgentRow],
        redis_client: Any,
    ) -> dict[str, int]:
        api_key = self.settings.artificial_analysis_api_key
        if not api_key:
            log.info("artificial_analysis: no ARTIFICIAL_ANALYSIS_API_KEY, skipping")
            return {"fetched": 0, "written": 0, "spiked": 0, "changed": 0}

        got = await fetch_models(self._http, api_key)
        if got is None:
            return {"fetched": 0, "written": 0, "spiked": 0, "changed": 0}
        models, endpoint = got
        log.info("artificial_analysis: %d models from %s", len(models), endpoint)

        captured = datetime.now(UTC)
        # Upsert every benchmark row first, in a fixed order, and commit
        # straight away. Creating them lazily inside the long results
        # transaction held row locks on benchmarks that the benchmarks /
        # fm_leaderboards ingestors (running concurrently in the slow
        # tier) upsert in a different order — Postgres killed AA with
        # "deadlock detected" every night.
        bench_ids: dict[str, UUID] = {}
        for bench_slug, category in sorted(set(BENCHMARK_FIELD_MAP.values())):
            bench_ids[bench_slug] = await _ensure_benchmark(
                session, bench_slug, AA_SOURCE_URL, category=category, max_score=100.0
            )
        await session.commit()
        # Dedupe against priors loaded in two queries up front. The
        # old path ran a SELECT per (model, benchmark) — ~17 fields ×
        # hundreds of models — inside one transaction; on Neon from
        # the VPS that took ~20 min and the run died before commit,
        # so no AA data had landed since June.
        prior_results = await _latest_results(session)
        prior_signals = {
            src: await _latest_signals(session, src)
            for src in (
                SignalSource.OUTPUT_TOKENS_PER_SECOND,
                SignalSource.AA_COST_PER_TASK,
            )
        }
        results_written = 0
        signals_written = 0

        slug_to_agent = {
            a.slug.lower(): a.id
            for a in agents
            if a.entity_kind == "foundation_model"
        }
        by_agent = match_models(models, slug_to_agent)
        matched = len(by_agent)

        for aid, m in by_agent.items():
            # Benchmark fan-out.
            for aa_field, (bench_slug, _category) in BENCHMARK_FIELD_MAP.items():
                score = _to_percent(aa_field, _dig(m, aa_field))
                if score is None:
                    continue
                bid = bench_ids[bench_slug]
                if prior_results.get((aid, bid)) == score:
                    continue
                await _insert_result(session, aid, bid, captured, score)
                prior_results[(aid, bid)] = score
                results_written += 1

            # Efficiency: speed and cost per task. Per-token price
            # comes from OpenRouterPricingIngestor, which covers every
            # OpenRouter model rather than just the AA-matched ones.
            for src, value in (
                (SignalSource.OUTPUT_TOKENS_PER_SECOND, _first_number(m, SPEED_FIELDS)),
                (SignalSource.AA_COST_PER_TASK, _first_number(m, (COST_PER_TASK_FIELD,))),
            ):
                if value is None or prior_signals[src].get(aid) == value:
                    continue
                await _insert_signal(session, aid, src, value, captured)
                prior_signals[src][aid] = value
                signals_written += 1

        await session.commit()
        log.info(
            "artificial_analysis: %d models fetched, %d matched, "
            "%d benchmark rows, %d signal rows",
            len(models),
            matched,
            results_written,
            signals_written,
        )
        return {
            "fetched": matched,
            "written": results_written + signals_written,
            "spiked": 0,
            "changed": 0,
            "matched": matched,
            "benchmark_rows": results_written,
            "signal_rows": signals_written,
        }


# ----------------------------------------------------------------- helpers


def _dig(obj: dict[str, Any], path: str) -> Any:
    """Walk a dotted path into a nested dict. Returns None on miss."""
    cur: Any = obj
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
        if cur is None:
            return None
    return cur


async def _ensure_benchmark(
    session: AsyncSession,
    slug: str,
    url: str,
    category: str,
    max_score: float,
) -> UUID:
    """Upsert the benchmarks row, return its id."""
    await session.execute(
        text(
            """
            INSERT INTO benchmarks (id, name, source_url, category, max_score, last_scraped_at)
            VALUES (gen_random_uuid(), :n, :u, :c, :m, NOW())
            ON CONFLICT (name) DO UPDATE SET
                source_url = EXCLUDED.source_url,
                category = EXCLUDED.category,
                max_score = EXCLUDED.max_score,
                last_scraped_at = NOW()
            """
        ),
        {"n": slug, "u": url, "c": category, "m": max_score},
    )
    r = await session.execute(
        text("SELECT id FROM benchmarks WHERE name = :n"), {"n": slug}
    )
    return cast(UUID, r.scalar_one())


async def _latest_results(
    session: AsyncSession,
) -> dict[tuple[UUID, UUID], float]:
    """Latest score per (agent, benchmark), in one query."""
    r = await session.execute(
        text(
            """
            SELECT DISTINCT ON (agent_id, benchmark_id)
                agent_id, benchmark_id, score
            FROM benchmark_results
            ORDER BY agent_id, benchmark_id, captured_at DESC
            """
        )
    )
    return {(row[0], row[1]): float(row[2]) for row in r}


async def _latest_signals(
    session: AsyncSession, source: SignalSource
) -> dict[UUID, float]:
    """Latest value per agent for one signal source, in one query."""
    r = await session.execute(
        text(
            """
            SELECT DISTINCT ON (agent_id) agent_id, value
            FROM signals
            WHERE source = CAST(:src AS signal_source)
            ORDER BY agent_id, captured_at DESC
            """
        ),
        {"src": source.value},
    )
    return {row[0]: float(row[1]) for row in r}


async def _insert_result(
    session: AsyncSession,
    agent_id: UUID,
    benchmark_id: UUID,
    captured_at: datetime,
    score: float,
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO benchmark_results (agent_id, benchmark_id, captured_at, score)
            VALUES (:aid, :bid, :ts, :s)
            ON CONFLICT (agent_id, benchmark_id, captured_at) DO UPDATE SET
                score = EXCLUDED.score
            """
        ),
        {"aid": agent_id, "bid": benchmark_id, "ts": captured_at, "s": score},
    )


async def _insert_signal(
    session: AsyncSession,
    agent_id: UUID,
    source: SignalSource,
    value: float,
    captured_at: datetime,
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO signals (id, captured_at, agent_id, source, value)
            VALUES (gen_random_uuid(), :ts, :aid, CAST(:src AS signal_source), :val)
            """
        ),
        {"ts": captured_at, "aid": agent_id, "src": source.value, "val": value},
    )
