"""Keep the persons who cannot approve an item that comes from a different text.

`nodes.source_item_id` is the item that `keep_both` copied (Ruling K110). A section of the book
study keeps the persons whose comment or corrected answer went to the LLM (Ruling K111). An answer
keeps each person who corrected it (Ruling K116).

Revision ID: 0058
Revises: 0057
"""

from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE nodes ADD COLUMN source_item_id uuid")
    op.execute("ALTER TABLE study_sections ADD COLUMN contributor_ids uuid[] NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE study_questions ADD COLUMN writer_ids uuid[] NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.execute("ALTER TABLE study_questions DROP COLUMN writer_ids")
    op.execute("ALTER TABLE study_sections DROP COLUMN contributor_ids")
    op.execute("ALTER TABLE nodes DROP COLUMN source_item_id")
