"""Add the text versions of a page and their review.

Revision ID: 0032
Revises: 0031
"""

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE text_versions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL,
            page_id uuid NOT NULL REFERENCES pages(id),
            text text NOT NULL,
            origin varchar(20) NOT NULL CHECK (origin IN ('etext', 'ocr_a', 'ocr_b', 'edited')),
            status varchar(20) NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'rejected', 'released', 'replaced')),
            version integer NOT NULL,
            created_by uuid NOT NULL REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            reason text,
            UNIQUE (page_id, version),
            UNIQUE (item_id, version)
        );
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            DROP CONSTRAINT review_items_status_check,
            ADD CONSTRAINT review_items_item_type_check
                CHECK (item_type IN ('passage', 'translation', 'page_text')),
            ADD CONSTRAINT review_items_status_check
                CHECK (status IN ('open', 'approved', 'rejected', 'replaced'))
        """
    )


def downgrade() -> None:
    # Only a page text can have the status "replaced".
    op.execute(
        """
        DELETE FROM approvals USING review_items
            WHERE review_items.id = review_item_id AND item_type = 'page_text';
        DELETE FROM review_items WHERE item_type = 'page_text';
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            DROP CONSTRAINT review_items_status_check,
            ADD CONSTRAINT review_items_item_type_check
                CHECK (item_type IN ('passage', 'translation')),
            ADD CONSTRAINT review_items_status_check
                CHECK (status IN ('open', 'approved', 'rejected'));
        DROP TABLE text_versions
        """
    )
