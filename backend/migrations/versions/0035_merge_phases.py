"""Join the migrations of Phase 1 (0019, 0020) and Phase 2 (0030 to 0034).

The two branches start at 0018. A database at 0020 or at 0034 can go up to this head.
This migration changes no table.

Revision ID: 0035
Revises: 0020, 0034
"""

revision = "0035"
down_revision = ("0020", "0034")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
