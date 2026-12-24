"""Keep the judgement of a reviewer or an expert about the sources, before the text shows (R5).

A judgement of the review queue is a row of `approvals`: the purge, the delete, and the history
already cover it. A forge draft is private, so its judgements have their own table.

Revision ID: 0051
Revises: 0050
"""

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

_DECISIONS = "'approve', 'reject', 'add_detail', 'ask_expert'"


def _check(decisions: str) -> str:
    return f"""
        ALTER TABLE approvals DROP CONSTRAINT approvals_decision_check,
            ADD CONSTRAINT approvals_decision_check CHECK (decision IN ({decisions}));
    """


def upgrade() -> None:
    op.execute(_check(f"{_DECISIONS}, 'judgement'"))
    op.execute(
        """
        CREATE UNIQUE INDEX approvals_judgement_idx ON approvals (review_item_id, approver_id)
            WHERE decision = 'judgement';
        CREATE TABLE personal.forge_judgements (
            draft_id uuid NOT NULL REFERENCES personal.forge_drafts(id) ON DELETE CASCADE,
            expert_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            text text NOT NULL,
            at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (draft_id, expert_id)
        )
        """
    )


def downgrade() -> None:
    # With a judgement in the review queue, the old CHECK refuses the row. The downgrade stops.
    op.execute("DROP TABLE personal.forge_judgements; DROP INDEX approvals_judgement_idx;")
    op.execute(_check(_DECISIONS))
