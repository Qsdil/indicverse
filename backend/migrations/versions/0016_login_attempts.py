"""Add the login attempts of each user and the last TOTP step.

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE login_attempts (
            key_hash varchar(64) PRIMARY KEY,
            failures integer NOT NULL,
            blocked_until timestamptz,
            last_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX login_attempts_last_at_idx ON login_attempts (last_at);
        ALTER TABLE users ADD COLUMN totp_last_step bigint
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN totp_last_step; DROP TABLE login_attempts")
