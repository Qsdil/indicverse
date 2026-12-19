"""Set the found limits to 100: a found result needs all the normalized letters.

Revision ID: 0013
Revises: 0012
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE adapt_params
        SET value = 100, version = version + 1, updated_by = NULL, updated_at = now(),
            reason = 'user decision 2026-12-19: exact letters only'
        WHERE name IN ('quote.found_ratio', 'quote.translation_found_ratio')
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE adapt_params
        SET value = CASE name WHEN 'quote.found_ratio' THEN 92 ELSE 95 END,
            version = version - 1, updated_by = NULL, updated_at = now(),
            reason = 'initial value'
        WHERE name IN ('quote.found_ratio', 'quote.translation_found_ratio')
        """
    )
