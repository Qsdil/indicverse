"""Store the path of a file relative to the storage directory.

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op

from app.config import get_settings

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The hash gives the path. So a restore can use a different directory.
    op.execute("UPDATE files SET storage_path = left(sha256, 2) || '/' || sha256")


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("UPDATE files SET storage_path = :root || '/' || storage_path"),
        {"root": get_settings().storage_dir.rstrip("/")},
    )
