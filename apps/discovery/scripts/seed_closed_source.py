"""List closed-source products that discovery can't find.

Discovery reads GitHub, package registries and the like, so a product
with no public code never becomes a candidate. This adds the hand-checked
ones in ``seed_closed_source.json``. For each it writes:

- the agent, admitted, with ``closed_source`` in ``eligibility_reasons``.
  The scorer reads that and counts what can't be measured as typical.
- a ``manual`` candidate row holding ``search_phrase``, which is where
  ingestion looks for facts about an agent.

Safe to run again: it updates its own rows after an edit to the JSON. A
slug already used by an agent it didn't add is reported and left alone.
Prints what it would do. Nothing is written without --apply.

    docker compose exec discovery python -m scripts.seed_closed_source
    docker compose exec discovery python -m scripts.seed_closed_source --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from discovery.config import get_settings
from discovery.promoter import _attach_tag
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

SEED_PATH = Path(__file__).parent / "seed_closed_source.json"


async def seed_products(session: AsyncSession, products: list[dict[str, Any]]) -> list[str]:
    notes: list[str] = []
    for p in products:
        slug = p["slug"]
        existing = (
            await session.execute(
                text(
                    "SELECT id, eligibility_reasons->>'closed_source' = 'true' AS ours "
                    "FROM agents WHERE slug = :s"
                ),
                {"s": slug},
            )
        ).first()
        if existing is not None and not existing.ours:
            notes.append(f"SKIP {slug}: slug belongs to an agent this script didn't add")
            continue
        reasons = {"closed_source": True, "company": p.get("company"), "via": "hand-checked list"}
        values = {
            "slug": slug,
            "name": p["name"],
            "description": p["description"],
            "homepage": p["homepage_url"],
            "packages": json.dumps(p["package_names"]) if p.get("package_names") else None,
            "reasons": json.dumps({k: v for k, v in reasons.items() if v}),
        }
        if existing is None:
            agent_id = (
                await session.execute(
                    text(
                        """
                        INSERT INTO agents (
                            id, slug, name, description, homepage_url, entity_kind,
                            package_names, discovered_via, eligibility_status,
                            eligibility_reasons, last_admitted_check_at
                        ) VALUES (
                            gen_random_uuid(), :slug, :name, :description, :homepage,
                            'application', CAST(:packages AS jsonb), 'manual', 'admitted',
                            CAST(:reasons AS jsonb), now()
                        ) RETURNING id
                        """
                    ),
                    values,
                )
            ).scalar_one()
            await session.execute(
                text(
                    """
                    INSERT INTO events (id, kind, agent_id, payload)
                    VALUES (gen_random_uuid(), 'agent_admitted', :aid, CAST(:p AS jsonb))
                    """
                ),
                {
                    "aid": agent_id,
                    "p": json.dumps({"slug": slug, "name": p["name"], "via": "manual"}),
                },
            )
            notes.append(f"ADD  {slug}")
        else:
            agent_id = existing.id
            await session.execute(
                text(
                    """
                    UPDATE agents SET name = :name, description = :description,
                        homepage_url = :homepage, package_names = CAST(:packages AS jsonb),
                        eligibility_reasons = CAST(:reasons AS jsonb)
                    WHERE id = :id
                    """
                ),
                {**{k: v for k, v in values.items() if k != "slug"}, "id": agent_id},
            )
            notes.append(f"KEEP {slug}: refreshed")
        await session.execute(
            text(
                """
                INSERT INTO discovery_candidates
                    (id, source, source_id, raw_payload, promoted_to_agent_id)
                VALUES (gen_random_uuid(), 'manual', :sid, CAST(:payload AS jsonb), :aid)
                ON CONFLICT (source, source_id) DO UPDATE
                    SET raw_payload = EXCLUDED.raw_payload,
                        promoted_to_agent_id = EXCLUDED.promoted_to_agent_id
                """
            ),
            {
                "sid": f"closed-source:{slug}",
                "aid": agent_id,
                "payload": json.dumps({"name": p["name"], "search_phrase": p["search_phrase"]}),
            },
        )
        if p.get("capability"):
            await _attach_tag(session, agent_id, "capability", p["capability"])
    return notes


async def main(apply: bool) -> None:
    products = json.loads(SEED_PATH.read_text(encoding="utf-8"))["products"]
    url = get_settings().database_url
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]
    engine = create_async_engine(url)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        for note in await seed_products(session, products):
            print(note)
        if apply:
            await session.commit()
            print("done")
        else:
            await session.rollback()
            print("dry run: nothing written, add --apply")
    await engine.dispose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true")
    asyncio.run(main(ap.parse_args().apply))
