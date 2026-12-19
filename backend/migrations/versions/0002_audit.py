"""Add the audit log with a hash chain and a no-change trigger.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE audit_log (
            id bigserial PRIMARY KEY,
            at timestamptz NOT NULL,
            actor_id uuid,
            actor_role varchar(50),
            action varchar(100) NOT NULL,
            target_type varchar(100) NOT NULL,
            target_id varchar(100) NOT NULL,
            reason text,
            before_hash varchar(64),
            after_hash varchar(64),
            prev_hash varchar(64) NOT NULL,
            row_hash varchar(64) NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_audit_log_target ON audit_log (target_type, target_id)")
    op.execute(
        """
        CREATE FUNCTION audit_log_no_change() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log rows cannot be changed or deleted';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_log_no_change
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION audit_log_no_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS audit_log_no_change()")
    op.execute("DROP TABLE IF EXISTS audit_log")
