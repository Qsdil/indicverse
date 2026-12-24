"""Add the everyday questions of the rules, and the weight of their search source.

Each version of the questions has its own review. The search uses only the approved questions of
the active rule version. A weight of 0 stops the source.

Revision ID: 0057
Revises: 0056
"""

from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE question_sets (
            id uuid PRIMARY KEY,
            -- The item id of the rule. The review item of the questions has the same id.
            item_id uuid NOT NULL,
            version integer NOT NULL,
            rule_version integer NOT NULL,
            status varchar(20) NOT NULL
                CHECK (status IN ('draft', 'approved', 'rejected', 'replaced')),
            -- NULL: a person wrote the questions.
            model text,
            prompt_version integer,
            created_by uuid NOT NULL REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (item_id, version)
        );
        CREATE TABLE rule_questions (
            id uuid PRIMARY KEY,
            set_id uuid NOT NULL REFERENCES question_sets(id) ON DELETE CASCADE,
            position integer NOT NULL,
            language varchar(2) NOT NULL CHECK (language IN ('en', 'hi')),
            text text NOT NULL,
            key text NOT NULL,
            embedding vector(1024)
        );
        CREATE INDEX rule_questions_set_idx ON rule_questions (set_id);
        CREATE INDEX rule_questions_key_trgm_idx ON rule_questions USING gin (key gin_trgm_ops);
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check CHECK (item_type IN (
                'passage', 'translation', 'commentary', 'page_text', 'node', 'link', 'questions'));
        INSERT INTO adapt_params (name, value, reason)
            VALUES ('rank.question', 1.0, 'initial value')
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM adapt_params WHERE name = 'rank.question';
        DELETE FROM approvals USING review_items
            WHERE review_items.id = review_item_id AND item_type = 'questions';
        DELETE FROM review_items WHERE item_type = 'questions';
        ALTER TABLE review_items
            DROP CONSTRAINT review_items_item_type_check,
            ADD CONSTRAINT review_items_item_type_check CHECK (item_type IN (
                'passage', 'translation', 'commentary', 'page_text', 'node', 'link'));
        DROP TABLE rule_questions, question_sets
        """
    )
