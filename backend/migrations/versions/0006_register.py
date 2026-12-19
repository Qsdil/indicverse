"""Add the book register.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE sources (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            code varchar(50) NOT NULL UNIQUE,
            title_en text NOT NULL,
            title_iast text NOT NULL DEFAULT 'Not stated',
            title_dev text NOT NULL DEFAULT 'Not stated',
            title_hi text NOT NULL DEFAULT 'Not stated',
            aliases text[] NOT NULL DEFAULT '{}',
            author text NOT NULL DEFAULT 'Not stated',
            tradition_tags text[] NOT NULL DEFAULT '{}',
            period varchar(20) NOT NULL,
            language text NOT NULL DEFAULT 'Not stated',
            script text NOT NULL DEFAULT 'Not stated',
            area varchar(30) NOT NULL
        );
        CREATE TABLE editions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            source_id uuid NOT NULL REFERENCES sources(id),
            code varchar(50) NOT NULL UNIQUE,
            title text NOT NULL,
            editor text NOT NULL DEFAULT 'Not stated',
            publisher text NOT NULL DEFAULT 'Not stated',
            year integer,
            rights_status varchar(20) NOT NULL DEFAULT 'unknown',
            show_page_images boolean NOT NULL DEFAULT false,
            licence_note text NOT NULL DEFAULT 'Not stated'
        );
        CREATE TABLE files (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            edition_id uuid NOT NULL REFERENCES editions(id),
            file_name text NOT NULL,
            sha256 char(64) NOT NULL UNIQUE,
            mime varchar(100) NOT NULL,
            size bigint NOT NULL,
            storage_path text NOT NULL,
            created_by uuid REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE files; DROP TABLE editions; DROP TABLE sources")
