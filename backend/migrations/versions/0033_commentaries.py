"""Add the commentaries and the links from the passages to their pages.

Revision ID: 0033
Revises: 0032
"""

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A link is to the item of a passage. So each version of the passage has the same pages.
    op.execute(
        """
        CREATE TABLE passage_pages (
            passage_item_id uuid NOT NULL,
            page_id uuid NOT NULL REFERENCES pages(id),
            position integer NOT NULL,
            PRIMARY KEY (passage_item_id, page_id)
        );
        CREATE INDEX passage_pages_page_idx ON passage_pages (page_id);
        CREATE TABLE commentaries (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL,
            passage_item_id uuid NOT NULL,
            commentator text NOT NULL,
            school text NOT NULL,
            language varchar(10) NOT NULL,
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
        CREATE INDEX commentaries_passage_idx ON commentaries (passage_item_id);
        CREATE INDEX commentaries_release_idx ON commentaries (release_id);
        CREATE UNIQUE INDEX commentaries_one_released_idx ON commentaries (item_id)
            WHERE status = 'released';
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check
                CHECK (item_type IN ('passage', 'translation', 'commentary', 'page_text'))
        """
    )


def downgrade() -> None:
    # A release with a commentary in its manifest stays. The old code marks it as not valid, so
    # its other texts are not public. A new upgrade does not correct this.
    op.execute(
        """
        DELETE FROM approvals USING review_items
            WHERE review_items.id = review_item_id AND item_type = 'commentary';
        DELETE FROM review_items WHERE item_type = 'commentary';
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check
                CHECK (item_type IN ('passage', 'translation', 'page_text'));
        DROP TABLE commentaries;
        DROP TABLE passage_pages
        """
    )
