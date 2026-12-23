"""Add the table of the rule updates.

Revision ID: 0048
Revises: 0047
"""

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE rule_updates (
            id uuid PRIMARY KEY,
            rule_item_id uuid NOT NULL,
            -- The version that the new information is about. A later release ends the update.
            rule_version integer NOT NULL,
            trigger varchar(30) NOT NULL CHECK (trigger IN (
                'source_changed', 'new_text', 'corrected_text', 'expert_note', 'feedback',
                'failed_test'
            )),
            kind varchar(30) NOT NULL CHECK (kind IN (
                'supports', 'adds_condition', 'adds_exception', 'narrows', 'broadens',
                'contradicts', 'replaces_source_text', 'no_change'
            )),
            evidence jsonb NOT NULL,
            evidence_hash varchar(64) NOT NULL,
            draft_version integer,
            decision varchar(20) CHECK (decision IN (
                'accept', 'edit', 'reject', 'keep_both', 'ask_expert'
            )),
            decided_by uuid REFERENCES users(id),
            reason text,
            at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (rule_item_id, rule_version) REFERENCES nodes (item_id, version)
                ON DELETE CASCADE
        );
        CREATE INDEX rule_updates_rule_idx ON rule_updates (rule_item_id, rule_version)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE rule_updates")
