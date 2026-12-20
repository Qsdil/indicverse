"""Put the Vedic letter "ळ" in the search keys.

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op

from app.modules.search.normalize import to_key

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

# Unicode has also one character for this letter with a nukta: U+0934.
HAS_LETTER = "(text_dev LIKE '%ळ%' OR text_dev LIKE '%\u0934%')"


def upgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(sa.text(f"SELECT id, text_dev FROM passages WHERE {HAS_LETTER}"))
    for row in rows.all():
        connection.execute(
            sa.text("UPDATE passages SET key_slp1 = :key WHERE id = :id"),
            {"key": to_key(row.text_dev), "id": row.id},
        )


def downgrade() -> None:
    # The earlier keys do not have this letter.
    op.execute(f"UPDATE passages SET key_slp1 = translate(key_slp1, 'L|', '') WHERE {HAS_LETTER}")
