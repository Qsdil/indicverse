"""Add the links between knowledge items.

Revision ID: 0039
Revises: 0038
"""

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE links (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL,
            version integer NOT NULL DEFAULT 1,
            from_item_id uuid NOT NULL,
            to_item_id uuid NOT NULL,
            type varchar(20) NOT NULL CHECK (type IN (
                'from', 'mentions', 'has_sense', 'refers_to', 'supports', 'contradicts',
                'exception_to', 'comments_on', 'variant_of', 'bridges_to')),
            weight double precision NOT NULL DEFAULT 1 CHECK (weight > 0 AND weight <= 1),
            evidence_passage_id uuid,
            origin_source text NOT NULL DEFAULT 'Not stated',
            origin_version text NOT NULL DEFAULT 'Not stated',
            status varchar(20) NOT NULL DEFAULT 'draft' CHECK (status IN (
                'draft', 'approved', 'released', 'rejected', 'disputed', 'stale', 'suspended',
                'replaced')),
            created_by uuid NOT NULL REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            release_id uuid,
            CONSTRAINT links_item_id_version_key UNIQUE (item_id, version),
            CONSTRAINT links_ends_check CHECK (from_item_id <> to_item_id)
        );
        CREATE INDEX links_from_idx ON links (from_item_id);
        CREATE INDEX links_to_idx ON links (to_item_id);
        CREATE INDEX links_release_idx ON links (release_id);
        CREATE UNIQUE INDEX links_one_active_idx ON links (item_id)
            WHERE status IN ('released', 'stale');
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check CHECK (item_type IN (
                'passage', 'translation', 'commentary', 'page_text', 'node', 'link'))
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM approvals USING review_items
            WHERE review_items.id = review_item_id AND item_type = 'link';
        DELETE FROM review_items WHERE item_type = 'link';
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check
                CHECK (item_type IN ('passage', 'translation', 'commentary', 'page_text', 'node'));
        DROP TABLE links
        """
    )
