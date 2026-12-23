"""Add the private drafts of the Rule Forge.

Revision ID: 0046
Revises: 0045
"""

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE personal.forge_drafts (
            id uuid PRIMARY KEY,
            owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            state varchar(20) NOT NULL CHECK (state IN (
                'temp', 'expert_review', 'expert_approved', 'user_approved', 'stored'
            )),
            label text NOT NULL,
            area varchar(30) NOT NULL,
            passage_item_ids uuid[] NOT NULL CHECK (cardinality(passage_item_ids) > 0),
            connection varchar(20) CHECK (connection IN (
                'citation', 'commentary', 'same_concept', 'analogy'
            )),
            claims jsonb NOT NULL,
            rule jsonb,
            doubts jsonb NOT NULL,
            counter_cases jsonb NOT NULL,
            line_changes jsonb NOT NULL,
            questions jsonb NOT NULL,
            expert_note text,
            expert_id uuid REFERENCES users(id) ON DELETE SET NULL,
            revision integer NOT NULL,
            node_code text,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX forge_drafts_owner_idx ON personal.forge_drafts (owner_id);
        CREATE INDEX forge_drafts_review_idx ON personal.forge_drafts (area)
            WHERE state = 'expert_review'
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE personal.forge_drafts")
