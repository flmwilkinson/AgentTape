"""add aa_cost_per_task signal source

What Artificial Analysis spent, in USD, running a model through one
Intelligence Index task, reasoning tokens included. Efficiency uses it
in preference to the per-token price: a model that is cheap per token
but thinks for ten times as long costs more per answer.

Written by apps/ingestion/sources/artificial_analysis.py.

Revision ID: 0015_aa_cost_per_task
Revises: 0014_fm_community
Create Date: 2026-12-09
"""
from __future__ import annotations

from alembic import op

revision = "0015_aa_cost_per_task"
down_revision = "0014_fm_community"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE can't run inside a transaction.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE signal_source ADD VALUE IF NOT EXISTS 'aa_cost_per_task'")


def downgrade() -> None:
    # Postgres can't drop enum values; rows using them are harmless.
    pass
