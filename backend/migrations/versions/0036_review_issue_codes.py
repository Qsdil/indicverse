"""Keep the parser issues of an imported verse on its review item.

Revision ID: 0036
Revises: 0035
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "review_items",
        sa.Column("issue_codes", postgresql.JSONB, server_default="[]", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("review_items", "issue_codes")
