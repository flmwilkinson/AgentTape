"""add foundation-model Community signals

Two new ``signal_source`` values for the Community pillar of
foundation models, which had no data for any model:

* lmarena_votes — blind head-to-head votes cast for the model on
  LMArena (overall category, summed over reasoning-effort entries).
  Covers closed models.
* hf_derivative_models — fine-tunes, adapters, quantizations and
  merges built on the model's Hugging Face repo (open weights).

Both are written by apps/ingestion/sources/fm_community.py.

Revision ID: 0014_fm_community
Revises: 0013_efficiency_view
Create Date: 2026-12-09
"""
from __future__ import annotations

from alembic import op

revision = "0014_fm_community"
down_revision = "0013_efficiency_view"
branch_labels = None
depends_on = None


NEW_VALUES = (
    "lmarena_votes",
    "hf_derivative_models",
)


def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE can't run inside a transaction.
    with op.get_context().autocommit_block():
        for v in NEW_VALUES:
            op.execute(f"ALTER TYPE signal_source ADD VALUE IF NOT EXISTS '{v}'")


def downgrade() -> None:
    # Postgres can't drop enum values; rows using them are harmless.
    pass
