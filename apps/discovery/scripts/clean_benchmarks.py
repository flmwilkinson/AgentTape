"""Delete model prices that were stored as benchmark scores.

Until January 2027 the llm-stats scraper stored the rightmost number in a
row. Once that site added a "Cost" column, the number was a price, so
GPT-6.3 Astra's GPQA was stored as 40 ($40 per million output tokens)
instead of 96.6.

Right and wrong scraped rows look alike, so this deletes every row the
scraper wrote for its six benchmarks. The fixed scraper stores the
current ones again on its next daily run. Artificial Analysis reports
some of the same benchmarks, and its rows are kept: each of its runs
stamps one time on everything it writes, including benchmarks that come
from nowhere else.

Prints what it would do. Nothing is written without --apply.

    docker compose exec discovery python -m scripts.clean_benchmarks
    docker compose exec discovery python -m scripts.clean_benchmarks --apply
"""
from __future__ import annotations

import argparse
import asyncio

from discovery.config import get_settings
from discovery.db import _async_url
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

SCRAPED = ["gpqa-diamond", "aime-2025", "math", "humaneval", "livecodebench", "mmmu"]
ONLY_ARTIFICIAL_ANALYSIS = [
    "aa-intelligence-index", "aa-coding-index", "aa-math-index", "aa-agentic-index", "aa-lcr",
    "hle", "scicode", "ifbench", "math-500", "aime-2024", "tau2-bench-telecom", "tau-banking",
    "terminal-bench-hard", "terminal-bench-2-1",
]


async def delete_scraped(session: AsyncSession) -> list[str]:
    rows = (
        await session.execute(
            text(
                """
                WITH gone AS (
                    DELETE FROM benchmark_results r USING benchmarks b
                    WHERE b.id = r.benchmark_id AND b.name = ANY(:scraped)
                      AND r.captured_at NOT IN (
                          SELECT x.captured_at FROM benchmark_results x
                          JOIN benchmarks y ON y.id = x.benchmark_id
                          WHERE y.name = ANY(:aa))
                    RETURNING b.name, r.agent_id, r.score
                )
                SELECT name, count(*) AS n, count(DISTINCT agent_id) AS agents,
                       count(*) FILTER (WHERE score > 100) AS impossible
                FROM gone GROUP BY name ORDER BY name
                """
            ),
            {"scraped": SCRAPED, "aa": ONLY_ARTIFICIAL_ANALYSIS},
        )
    ).all()
    return [
        f"{r.name:16}{r.n:6} rows, {r.agents} listings, {r.impossible} rows above 100" for r in rows
    ]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args()
    engine = create_async_engine(_async_url(get_settings().database_url))
    async with async_sessionmaker(engine)() as session:
        lines = await delete_scraped(session)
        if args.apply:
            await session.commit()
        else:
            await session.rollback()
    await engine.dispose()
    print("\n".join(lines) or "Nothing to clean.")
    print("\nWritten." if args.apply else "\nPreview only. Run again with --apply to write.")


if __name__ == "__main__":
    asyncio.run(main())
