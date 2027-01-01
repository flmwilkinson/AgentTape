"""widen signals.value from numeric(20, 6) to numeric(30, 6)

numeric(20, 6) stops at 10^14. On 2027-01-01 two models passed it on
30-day OpenRouter tokens (302 and 231 trillion), and each batch holding
one of them failed to insert.

Raising the precision at the same scale only changes the catalogue:
Postgres doesn't rewrite the table or its indexes, so this is quick at
any size. It reaches every partition through the parent.

Revision ID: 0017_wider_signal_value
Revises: 0016_openrouter_app_tokens
Create Date: 2027-01-01
"""
from __future__ import annotations

from alembic import op

revision = "0017_wider_signal_value"
down_revision = "0016_openrouter_app_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE signals ALTER COLUMN value TYPE numeric(30, 6)")


def downgrade() -> None:
    # Fails if a value above 10^14 is stored, rather than losing it.
    op.execute("ALTER TABLE signals ALTER COLUMN value TYPE numeric(20, 6)")
