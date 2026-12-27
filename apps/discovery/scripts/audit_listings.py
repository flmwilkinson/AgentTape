"""Check every existing listing against today's rules.

Before December 2026 projects were let in on thin evidence, so the site
lists model files, courses and reading lists as agents. This looks up
each listed project's full details and judges it the way a new find is
judged (``discovery.listing``):

  - not an agent, archived, or gone from GitHub: marked ``deprecated``,
    which takes it out of the rankings and keeps its page working;
  - unclear, or an agent with few users: left alone. Listings whose stars
    look bought are printed as "check" for you to look at;
  - renamed on GitHub, or carrying our placeholder description: updated.

Listings added by hand and foundation models aren't touched. To overrule
an answer, add the project to known_projects.json first.

Prints what it would do. Nothing is written without --apply.

    docker compose exec discovery python -m scripts.audit_listings
    docker compose exec discovery python -m scripts.audit_listings --apply
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from typing import Any

import httpx
from discovery import details
from discovery.config import Settings, get_settings
from discovery.listing import judge
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

PLACEHOLDER = "discovered AI agent"


async def audit(session: AsyncSession, http: httpx.AsyncClient, settings: Settings) -> list[str]:
    rows = (
        await session.execute(
            text(
                """
                SELECT id, slug, description, github_repo, hf_model_ids FROM agents
                WHERE eligibility_status = 'admitted' AND entity_kind = 'application'
                  AND discovered_via <> 'manual'
                ORDER BY slug
                """
            )
        )
    ).all()
    # The lookups take a few minutes. End the transaction so the database
    # isn't held open by it.
    await session.rollback()

    repos = {r.id: r.github_repo.removesuffix(".git") for r in rows if r.github_repo}
    found = await details.fetch(http, settings, list(repos.values()))
    unsure = [r for r, d in found.items() if d and judge(d).verdict == "unclear"]
    found |= await details.fetch(http, settings, unsure, readme=True)

    out: list[str] = []
    counts: Counter[str] = Counter()
    for row in rows:
        repo = repos.get(row.id)
        if repo is None:
            if row.hf_model_ids:
                await _retire(session, row.id)
                counts["removed: model file"] += 1
                out.append(f"remove  {row.slug}: model file on Hugging Face")
            else:
                counts["kept: no repository to check"] += 1
            continue
        if repo.lower() not in found:
            counts["kept: not a usable repository name"] += 1
            continue
        d: dict[str, Any] | None = found[repo.lower()]
        if d is None:
            await _retire(session, row.id)
            counts["removed: gone from GitHub"] += 1
            out.append(f"remove  {row.slug} ({repo}): gone from GitHub")
            continue
        j = judge(d)
        if j.verdict == "no":
            await _retire(session, row.id)
            counts[f"removed: {j.kind}"] += 1
            out.append(f"remove  {row.slug} ({repo}): {j.kind} ({j.why[:80]})")
            continue
        if j.verdict == "early" and " but " in j.why:
            out.append(f"check   {row.slug} ({repo}): {j.why}")
        counts[{"list": "kept", "early": "kept: few users yet"}.get(j.verdict, "kept: unclear")] += 1
        description = d.get("description") or (d.get("readme") or "").split("\n")[0][:280]
        placeholder = PLACEHOLDER in (row.description or "") and description
        if d["full_name"] != row.github_repo or placeholder:
            await session.execute(
                text("UPDATE agents SET github_repo = :r, description = :d WHERE id = :id"),
                {
                    "r": d["full_name"],
                    "d": description if placeholder else row.description,
                    "id": row.id,
                },
            )
            counts["updated: name or description"] += 1
    return [*out, "", *(f"{n:5} {what}" for what, n in sorted(counts.items()))]


async def _retire(session: AsyncSession, agent_id: Any) -> None:
    await session.execute(
        text(
            "UPDATE agents SET eligibility_status = CAST('deprecated' AS eligibility_status) "
            "WHERE id = :id"
        ),
        {"id": agent_id},
    )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.github_token:
        raise SystemExit("GITHUB_TOKEN is needed to look the projects up.")
    url = settings.database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(url)
    async with async_sessionmaker(engine)() as session, httpx.AsyncClient(timeout=60) as http:
        lines = await audit(session, http, settings)
        if args.apply:
            await session.commit()
        else:
            await session.rollback()
    await engine.dispose()
    print("\n".join(lines))
    print("\nWritten." if args.apply else "\nPreview only. Run again with --apply to write.")


if __name__ == "__main__":
    asyncio.run(main())
