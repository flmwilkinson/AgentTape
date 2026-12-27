"""latest_signals and latest_scores: current values without scanning history

``current_scores`` was a DISTINCT ON over every row in ``scores``. Each
read of it, even for one agent, walked the whole history, and scoring
looked up the newest reading of every signal one agent and one source at
a time. In December 2026 those two patterns were most of the database
bill.

Both current values now live in small tables that triggers keep up to
date on every insert, whoever does the inserting. Deleting an agent's
newest reading puts the one before it back, or nothing if there is none:
that is how readings credited to the wrong agent are removed.
``current_scores`` keeps its name and columns and reads ``latest_scores``.

``latest_signals`` holds two values. ``value`` is the newest reading.
``recorded_value`` is the newest one written to ``signals``: readings
arrive several times an hour, and history keeps at most about one an
hour. ``latest_scores.recorded_at`` does the same job for ``scores``.

Revision ID: 0017_latest_tables
Revises: 0016_openrouter_app_tokens
Create Date: 2026-12-27
"""
from __future__ import annotations

from alembic import op

revision = "0017_latest_tables"
down_revision = "0016_openrouter_app_tokens"
branch_labels = None
depends_on = None

SCORE_COLUMNS = (
    "agent_id, score_id, computed_at, agent_score, adoption, quality, momentum, "
    "community, manipulation_resistance, efficiency"
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE latest_signals (
            agent_id       uuid NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            source         signal_source NOT NULL,
            value          numeric(20, 6) NOT NULL,
            captured_at    timestamptz NOT NULL,
            recorded_value numeric(20, 6),
            recorded_at    timestamptz,
            PRIMARY KEY (agent_id, source)
        ) WITH (fillfactor = 80)
        """
    )
    op.execute(
        """
        INSERT INTO latest_signals
        SELECT DISTINCT ON (agent_id, source)
            agent_id, source, value, captured_at, value, captured_at
        FROM signals
        ORDER BY agent_id, source, captured_at DESC
        """
    )
    op.execute(
        """
        CREATE FUNCTION keep_latest_signals() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO latest_signals AS l
                (agent_id, source, value, captured_at, recorded_value, recorded_at)
            SELECT DISTINCT ON (agent_id, source)
                agent_id, source, value, captured_at, value, captured_at
            FROM new_rows
            ORDER BY agent_id, source, captured_at DESC
            ON CONFLICT (agent_id, source) DO UPDATE SET
                value = CASE WHEN excluded.captured_at >= l.captured_at
                             THEN excluded.value ELSE l.value END,
                captured_at = greatest(excluded.captured_at, l.captured_at),
                recorded_value = excluded.recorded_value,
                recorded_at = excluded.recorded_at
            WHERE l.recorded_at IS NULL OR excluded.recorded_at >= l.recorded_at;
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER signals_keep_latest AFTER INSERT ON signals
        REFERENCING NEW TABLE AS new_rows
        FOR EACH STATEMENT EXECUTE FUNCTION keep_latest_signals()
        """
    )

    op.execute(
        """
        CREATE FUNCTION forget_deleted_signals() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            WITH gone AS (
                DELETE FROM latest_signals l USING (
                    SELECT agent_id, source, max(captured_at) AS captured_at
                    FROM old_rows GROUP BY agent_id, source
                ) o
                WHERE l.agent_id = o.agent_id AND l.source = o.source
                  AND o.captured_at >= l.recorded_at
                RETURNING l.agent_id, l.source
            )
            INSERT INTO latest_signals
                (agent_id, source, value, captured_at, recorded_value, recorded_at)
            SELECT g.agent_id, g.source, s.value, s.captured_at, s.value, s.captured_at
            FROM gone g
            JOIN agents a ON a.id = g.agent_id
            JOIN LATERAL (
                SELECT value, captured_at FROM signals
                WHERE agent_id = g.agent_id AND source = g.source
                ORDER BY captured_at DESC LIMIT 1
            ) s ON true;
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER signals_forget_deleted AFTER DELETE ON signals
        REFERENCING OLD TABLE AS old_rows
        FOR EACH STATEMENT EXECUTE FUNCTION forget_deleted_signals()
        """
    )

    op.execute(
        f"""
        CREATE TABLE latest_scores AS
        SELECT {SCORE_COLUMNS}, computed_at AS recorded_at FROM current_scores
        """
    )
    op.execute(
        """
        ALTER TABLE latest_scores
            SET (fillfactor = 80),
            ADD PRIMARY KEY (agent_id),
            ADD FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION keep_latest_scores() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO latest_scores AS l ({SCORE_COLUMNS}, recorded_at)
            SELECT DISTINCT ON (agent_id)
                agent_id, id, computed_at, agent_score, adoption, quality,
                momentum, community, manipulation_resistance, efficiency, computed_at
            FROM new_rows
            ORDER BY agent_id, computed_at DESC
            ON CONFLICT (agent_id) DO UPDATE SET
                score_id = excluded.score_id,
                computed_at = excluded.computed_at,
                agent_score = excluded.agent_score,
                adoption = excluded.adoption,
                quality = excluded.quality,
                momentum = excluded.momentum,
                community = excluded.community,
                manipulation_resistance = excluded.manipulation_resistance,
                efficiency = excluded.efficiency,
                recorded_at = excluded.recorded_at
            WHERE excluded.computed_at >= l.computed_at;
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER scores_keep_latest AFTER INSERT ON scores
        REFERENCING NEW TABLE AS new_rows
        FOR EACH STATEMENT EXECUTE FUNCTION keep_latest_scores()
        """
    )
    op.execute(
        f"CREATE OR REPLACE VIEW current_scores AS SELECT {SCORE_COLUMNS} FROM latest_scores"
    )
    op.execute("ANALYZE latest_signals")
    op.execute("ANALYZE latest_scores")


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE VIEW current_scores AS
        SELECT DISTINCT ON (agent_id)
            agent_id,
            id                         AS score_id,
            computed_at,
            agent_score,
            adoption,
            quality,
            momentum,
            community,
            manipulation_resistance,
            efficiency
        FROM scores
        ORDER BY agent_id, computed_at DESC
        """
    )
    op.execute("DROP TRIGGER scores_keep_latest ON scores")
    op.execute("DROP TRIGGER signals_keep_latest ON signals")
    op.execute("DROP TRIGGER signals_forget_deleted ON signals")
    op.execute("DROP FUNCTION keep_latest_scores()")
    op.execute("DROP FUNCTION keep_latest_signals()")
    op.execute("DROP FUNCTION forget_deleted_signals()")
    op.execute("DROP TABLE latest_scores")
    op.execute("DROP TABLE latest_signals")
