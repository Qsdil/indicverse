"""Add the knowledge items.

Revision ID: 0038
Revises: 0037
"""

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE SEQUENCE node_code_seq;
        CREATE TABLE nodes (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL,
            version integer NOT NULL DEFAULT 1,
            type varchar(20) NOT NULL CHECK (type IN (
                'source', 'passage', 'word', 'sense', 'entity', 'claim', 'rule', 'principle',
                'problem', 'idea', 'question', 'shelf')),
            code text NOT NULL,
            label text NOT NULL,
            data jsonb NOT NULL,
            area varchar(30) NOT NULL,
            status varchar(20) NOT NULL DEFAULT 'draft' CHECK (status IN (
                'draft', 'approved', 'released', 'rejected', 'disputed', 'stale', 'suspended',
                'replaced')),
            library varchar(10) NOT NULL DEFAULT 'shared'
                CHECK (library IN ('shared', 'personal')),
            owner_id uuid REFERENCES users(id),
            created_by uuid NOT NULL REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            reason text,
            release_id uuid,
            CONSTRAINT nodes_item_id_version_key UNIQUE (item_id, version),
            CONSTRAINT nodes_owner_check CHECK ((library = 'personal') = (owner_id IS NOT NULL))
        );
        CREATE INDEX nodes_code_idx ON nodes (code);
        CREATE INDEX nodes_release_idx ON nodes (release_id);
        CREATE UNIQUE INDEX nodes_one_active_idx ON nodes (item_id)
            WHERE status IN ('released', 'stale');
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check
                CHECK (item_type IN ('passage', 'translation', 'commentary', 'page_text', 'node'))
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM approvals USING review_items
            WHERE review_items.id = review_item_id AND item_type = 'node';
        DELETE FROM review_items WHERE item_type = 'node';
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check
                CHECK (item_type IN ('passage', 'translation', 'commentary', 'page_text'));
        DROP TABLE nodes;
        DROP SEQUENCE node_code_seq
        """
    )
