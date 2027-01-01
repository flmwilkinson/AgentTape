"""add openrouter_app_tokens_30d signal source

Tokens an agent (an "app" on OpenRouter) sent through OpenRouter in the
last 30 days, from OpenRouter's Data API. Feeds application Adoption,
where it can raise a score and never lower one.

Written by apps/ingestion/sources/openrouter_usage.py.

Revision ID: 0016_openrouter_app_tokens
Revises: 0015_aa_cost_per_task
Create Date: 2026-12-23
"""
from __future__ import annotations

from alembic import op

revision = "0016_openrouter_app_tokens"
down_revision = "0015_aa_cost_per_task"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE can't run inside a transaction.
    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE signal_source ADD VALUE IF NOT EXISTS 'openrouter_app_tokens_30d'"
        )


def downgrade() -> None:
    # Postgres can't drop enum values; rows using them are harmless.
    pass
