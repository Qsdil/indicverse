"""Add the reason of a change to each passage version.

Revision ID: 0014
Revises: 0013
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE passages ADD COLUMN change_reason text")


def downgrade() -> None:
    op.execute("ALTER TABLE passages DROP COLUMN change_reason")
