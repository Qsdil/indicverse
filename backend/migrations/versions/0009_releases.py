"""Add signed releases.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE releases (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            manifest jsonb NOT NULL,
            manifest_sha256 varchar(64) NOT NULL,
            signature text NOT NULL,
            releaser_id uuid NOT NULL REFERENCES users(id),
            note text,
            at timestamptz NOT NULL DEFAULT now(),
            valid boolean NOT NULL DEFAULT true
        );
        CREATE INDEX releases_at_idx ON releases (at DESC);
        CREATE INDEX passages_release_idx ON passages (release_id);
        CREATE INDEX translations_release_idx ON translations (release_id);
        CREATE UNIQUE INDEX passages_one_released_idx ON passages (item_id)
            WHERE status = 'released';
        CREATE UNIQUE INDEX translations_one_released_idx ON translations (item_id)
            WHERE status = 'released'
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX translations_one_released_idx; DROP INDEX passages_one_released_idx;"
        " DROP INDEX translations_release_idx; DROP INDEX passages_release_idx;"
        " DROP TABLE releases"
    )
