"""Add the results of the OCR engines.

Revision ID: 0031
Revises: 0030
"""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ocr_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            page_id uuid NOT NULL REFERENCES pages(id),
            slot varchar(1) NOT NULL CHECK (slot IN ('a', 'b')),
            engine text NOT NULL,
            engine_version text NOT NULL,
            text text NOT NULL,
            confidence double precision NOT NULL,
            lines jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_ocr_runs_page ON ocr_runs (page_id, slot, created_at);
        CREATE INDEX ix_jobs_ocr_page ON jobs ((payload->>'page_id')) WHERE type = 'ocr_page'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM jobs WHERE type = 'ocr_page';
        DROP INDEX ix_jobs_ocr_page;
        DROP TABLE ocr_runs
        """
    )
