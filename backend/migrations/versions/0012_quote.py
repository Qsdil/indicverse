"""Add the consented answers table and the rate counters.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The consented table has no column for an IP address, a client key, or a user agent.
    op.execute(
        """
        CREATE TABLE personal.consented_answers (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            at timestamptz NOT NULL DEFAULT now(),
            query text NOT NULL,
            ui_language varchar(5) NOT NULL,
            verdict varchar(20) NOT NULL,
            refs text[] NOT NULL DEFAULT '{}'
        );
        CREATE TABLE rate_counters (
            key_hash varchar(64) NOT NULL,
            window_start timestamptz NOT NULL,
            count integer NOT NULL,
            PRIMARY KEY (key_hash, window_start)
        );
        CREATE INDEX rate_counters_window_idx ON rate_counters (window_start)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE rate_counters; DROP TABLE personal.consented_answers")
