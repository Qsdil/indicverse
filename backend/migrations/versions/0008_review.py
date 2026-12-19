"""Add the review queue and approvals.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE review_items (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_type varchar(20) NOT NULL CHECK (item_type IN ('passage', 'translation')),
            item_id uuid NOT NULL,
            version integer NOT NULL,
            area varchar(30) NOT NULL,
            risk varchar(10) NOT NULL DEFAULT 'normal' CHECK (risk IN ('normal', 'high')),
            required_approvals integer NOT NULL DEFAULT 1,
            status varchar(20) NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'approved', 'rejected')),
            author_id uuid NOT NULL REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (item_type, item_id, version)
        );
        CREATE INDEX review_items_status_idx ON review_items (status, created_at DESC);
        CREATE TABLE approvals (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            review_item_id uuid NOT NULL REFERENCES review_items(id),
            approver_id uuid NOT NULL REFERENCES users(id),
            role varchar(30) NOT NULL,
            decision varchar(20) NOT NULL
                CHECK (decision IN ('approve', 'reject', 'add_detail', 'ask_expert')),
            note text,
            at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX approvals_item_idx ON approvals (review_item_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE approvals; DROP TABLE review_items")
