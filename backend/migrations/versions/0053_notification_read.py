"""Keep the time at which a user read a notification. Each user has an own row.

Revision ID: 0053
Revises: 0052
"""

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE notifications ADD COLUMN read_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE notifications DROP COLUMN read_at")
