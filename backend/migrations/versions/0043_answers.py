"""Add the answers of the engine and the switches of the answer paths.

Revision ID: 0043
Revises: 0042
"""

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE answer_paths (
            name varchar(20) PRIMARY KEY,
            enabled boolean NOT NULL,
            updated_by uuid REFERENCES users(id),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        INSERT INTO answer_paths (name, enabled) VALUES ('engine', true);
        CREATE TABLE personal.answers (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            situation_id uuid REFERENCES personal.situations(id) ON DELETE CASCADE,
            path varchar(20) NOT NULL REFERENCES answer_paths(name),
            language varchar(10) NOT NULL,
            verdict varchar(20) NOT NULL CHECK (verdict IN (
                'answered', 'needs_facts', 'no_rule', 'blocked'
            )),
            rule_versions jsonb NOT NULL,
            body jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX answers_user_idx ON personal.answers (user_id);
        CREATE INDEX answers_situation_idx ON personal.answers (situation_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE personal.answers; DROP TABLE answer_paths")
