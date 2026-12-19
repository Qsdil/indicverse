"""Add passages and translations.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE passages (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL,
            edition_id uuid NOT NULL REFERENCES editions(id),
            ref text NOT NULL,
            chapter integer,
            verse integer,
            padas jsonb NOT NULL,
            text_dev text NOT NULL,
            iast text NOT NULL,
            key_slp1 text NOT NULL,
            status varchar(20) NOT NULL DEFAULT 'draft',
            version integer NOT NULL DEFAULT 1,
            created_by uuid REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            release_id uuid,
            embedding vector(1024),
            UNIQUE (item_id, version)
        );
        CREATE INDEX passages_edition_ref_idx ON passages (edition_id, ref);
        CREATE INDEX passages_key_trgm_idx ON passages USING gin (key_slp1 gin_trgm_ops);
        CREATE TABLE translations (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL,
            passage_item_id uuid NOT NULL,
            language varchar(10) NOT NULL,
            translator text NOT NULL,
            text text NOT NULL,
            key_norm text NOT NULL,
            status varchar(20) NOT NULL DEFAULT 'draft',
            version integer NOT NULL DEFAULT 1,
            created_by uuid REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            release_id uuid,
            embedding vector(1024),
            UNIQUE (item_id, version)
        );
        CREATE INDEX translations_passage_idx ON translations (passage_item_id);
        CREATE INDEX translations_key_trgm_idx ON translations USING gin (key_norm gin_trgm_ops)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE translations; DROP TABLE passages")
