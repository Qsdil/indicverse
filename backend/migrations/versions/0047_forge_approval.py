"""Keep the passage versions that an expert reads in a forge draft.

Revision ID: 0047
Revises: 0046
"""

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # An approval of before has no versions. So its draft needs the expert again.
    op.execute(
        "ALTER TABLE personal.forge_drafts ADD COLUMN passage_versions jsonb NOT NULL DEFAULT '{}'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE personal.forge_drafts DROP COLUMN passage_versions")
