"""Add the situations of users.

Revision ID: 0041
Revises: 0040
"""

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE personal.situations (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            query text NOT NULL CHECK (length(query) <= 2000),
            language varchar(10) NOT NULL,
            facts jsonb NOT NULL,
            confirmed boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX situations_user_idx ON personal.situations (user_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE personal.situations")
