"""Tell in a forge draft that an LLM step runs, since when, and the error of the last step.

Revision ID: 0052
Revises: 0051
"""

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE personal.forge_drafts
            ADD COLUMN llm_step varchar(20) CHECK (llm_step IN ('claims', 'rule')),
            ADD COLUMN llm_started_at timestamptz,
            ADD COLUMN llm_error varchar(50),
            ADD CONSTRAINT forge_drafts_llm_step_start
                CHECK ((llm_step IS NULL) = (llm_started_at IS NULL))
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE personal.forge_drafts
            DROP COLUMN llm_step, DROP COLUMN llm_started_at, DROP COLUMN llm_error
        """
    )
