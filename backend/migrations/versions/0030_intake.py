"""Add the page records and the intake state of a file.

Revision ID: 0030
Revises: 0018
"""

from alembic import op

revision = "0030"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE files
            ADD COLUMN intake_status varchar(20) NOT NULL DEFAULT 'queued'
                CHECK (intake_status IN ('queued', 'running', 'done', 'failed')),
            ADD COLUMN intake_error text,
            ADD COLUMN kind varchar(20)
                CHECK (kind IN ('etext', 'pdf_text', 'scan', 'legacy_font')),
            ADD COLUMN page_count integer;
        CREATE TABLE pages (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            file_id uuid NOT NULL REFERENCES files(id),
            number integer NOT NULL CHECK (number >= 1),
            image_path text NOT NULL,
            clean_image_path text,
            width integer NOT NULL,
            height integer NOT NULL,
            text_layer text,
            text_source varchar(20) NOT NULL
                CHECK (text_source IN ('text_layer', 'ocr', 'none')),
            UNIQUE (file_id, number)
        );
        -- The files from before this migration also need their intake.
        INSERT INTO jobs (type, payload)
            SELECT 'intake_file', jsonb_build_object('file_id', id) FROM files
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM jobs WHERE type = 'intake_file';
        DROP TABLE pages;
        ALTER TABLE files
            DROP COLUMN intake_status,
            DROP COLUMN intake_error,
            DROP COLUMN kind,
            DROP COLUMN page_count
        """
    )
