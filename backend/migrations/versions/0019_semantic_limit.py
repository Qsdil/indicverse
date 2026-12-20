"""Set the limit of the meaning search to the measured value 0.72.

Revision ID: 0019
Revises: 0018
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

REASON = "measured with 26 paraphrases and 26 misattributed quotes"


def upgrade() -> None:
    # Keep a value that a person set. Only the initial value has version 1.
    op.execute(
        f"""
        UPDATE adapt_params
        SET value = 0.72, version = version + 1, updated_by = NULL, updated_at = now(),
            reason = '{REASON}'
        WHERE name = 'quote.semantic_min' AND value = 0.80 AND version = 1
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        UPDATE adapt_params
        SET value = 0.80, version = version - 1, updated_by = NULL, updated_at = now(),
            reason = 'initial value'
        WHERE name = 'quote.semantic_min' AND value = 0.72 AND version = 2
            AND reason = '{REASON}'
        """
    )
