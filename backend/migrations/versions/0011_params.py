"""Add the adaptive parameters with the initial quote thresholds.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE adapt_params (
            name varchar(100) PRIMARY KEY,
            value double precision NOT NULL,
            version integer NOT NULL DEFAULT 1,
            reason text NOT NULL,
            updated_by uuid REFERENCES users(id),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        INSERT INTO adapt_params (name, value, reason) VALUES
            ('quote.found_ratio', 92, 'initial value'),
            ('quote.close_ratio', 75, 'initial value'),
            ('quote.semantic_min', 0.80, 'initial value'),
            ('quote.min_found_key_len', 12, 'initial value'),
            ('quote.translation_found_ratio', 95, 'initial value'),
            ('quote.translation_min_len', 30, 'initial value'),
            ('quote.min_close_key_len', 8, 'initial value')
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE adapt_params")
