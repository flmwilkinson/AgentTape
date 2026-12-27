"""Undo two kinds of bad listing data.

1. Packages credited to the wrong project. For each admitted app with a
   GitHub repo and an npm / PyPI name, ask the registry whether the
   package comes from that repo. If not, drop the name and delete the
   download readings collected under it (the scorer uses the latest
   reading however old it is, so they would count forever).
   Names in seed_package_names.json are hand-checked and left alone.

2. The same project listed twice, as "claude-code" and
   "anthropics-claude-code". The higher-scored row stays; the other is
   marked ``deprecated``, which removes it from rankings and keeps its
   page working.

Prints what it would do. Nothing is written without --apply.

    docker compose exec discovery python -m scripts.clean_listings
    docker compose exec discovery python -m scripts.clean_listings --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
from discovery.config import get_settings
from discovery.package_owner import package_belongs_to
from discovery.promoter import repo_slugs
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

SOURCE_BY_ECOSYSTEM = {"npm": "npm_weekly", "pypi": "pypi_monthly"}
SEED_PATH = Path(__file__).parent / "seed_package_names.json"


async def clean_packages(
    session: AsyncSession, http: httpx.AsyncClient, seed: dict[str, Any]
) -> list[str]:
    rows = (
        await session.execute(
            text(
                """
                SELECT id, slug, github_repo, package_names FROM agents
                WHERE eligibility_status = 'admitted'
                  AND entity_kind = 'application'
                  AND github_repo IS NOT NULL AND package_names IS NOT NULL
                ORDER BY slug
                """
            )
        )
    ).all()
    sem = asyncio.Semaphore(6)

    async def check(row: Any, eco: str, pkg: str) -> tuple[Any, str, str, bool | None]:
        async with sem:
            return row, eco, pkg, await package_belongs_to(http, eco, pkg, row.github_repo)

    results = await asyncio.gather(
        *(
            check(r, eco, pkg)
            for r in rows
            for eco, pkg in (r.package_names or {}).items()
            if eco in SOURCE_BY_ECOSYSTEM and (seed.get(r.slug) or {}).get(eco) != pkg
        )
    )
    out: list[str] = []
    for row, eco, pkg, owned in results:
        if owned is None:
            out.append(f"unchecked  {row.slug}: {eco} {pkg} (no answer, left as is)")
        if owned is not False:
            continue
        await session.execute(
            text("UPDATE agents SET package_names = package_names - :eco WHERE id = :id"),
            {"eco": eco, "id": row.id},
        )
        deleted = await session.execute(
            text(
                "DELETE FROM signals WHERE agent_id = :id "
                "AND source = CAST(:src AS signal_source) RETURNING 1"
            ),
            {"id": row.id, "src": SOURCE_BY_ECOSYSTEM[eco]},
        )
        out.append(
            f"package    {row.slug} ({row.github_repo}): {eco} {pkg} isn't theirs, "
            f"{len(deleted.all())} readings"
        )
    return out


async def retire_duplicates(session: AsyncSession) -> list[str]:
    rows = (
        await session.execute(
            text(
                """
                SELECT a.id, a.slug, a.github_repo FROM agents a
                LEFT JOIN LATERAL (
                    SELECT agent_score FROM scores
                    WHERE agent_id = a.id ORDER BY computed_at DESC LIMIT 1
                ) s ON true
                WHERE a.eligibility_status = 'admitted'
                  AND a.entity_kind = 'application' AND a.github_repo IS NOT NULL
                ORDER BY s.agent_score DESC NULLS LAST, a.slug
                """
            )
        )
    ).all()
    by_repo: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        # Only rows named after the repo itself. Several packages from
        # one monorepo are separate listings.
        if r.slug in repo_slugs(r.github_repo):
            by_repo[r.github_repo.lower()].append(r)
    out: list[str] = []
    for repo, (keep, *extra) in sorted(by_repo.items()):
        for r in extra:
            await session.execute(
                text(
                    "UPDATE agents SET eligibility_status = "
                    "CAST('deprecated' AS eligibility_status) WHERE id = :id"
                ),
                {"id": r.id},
            )
            out.append(f"duplicate  {r.slug}: same repo as {keep.slug} ({repo})")
    return out


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args()

    url = get_settings().database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(url)
    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    async with async_sessionmaker(engine)() as session, httpx.AsyncClient(timeout=10) as http:
        lines = await clean_packages(session, http, seed)
        lines += await retire_duplicates(session)
        if args.apply:
            await session.commit()
        else:
            await session.rollback()
    await engine.dispose()
    print("\n".join(lines) or "Nothing to clean.")
    print("\nWritten." if args.apply else "\nPreview only. Run again with --apply to write.")


if __name__ == "__main__":
    asyncio.run(main())
