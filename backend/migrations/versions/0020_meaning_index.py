"""Add the HNSW indexes for the search by meaning.

Revision ID: 0020
Revises: 0019
"""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A vector of 2-byte numbers needs one half of the space. The search reads the full vectors
    # of the nearest texts again, so the order of the results has no loss of precision.
    op.execute(
        """
        CREATE INDEX passages_embedding_idx ON passages
            USING hnsw ((embedding::halfvec(1024)) halfvec_cosine_ops) WHERE status = 'released';
        CREATE INDEX translations_embedding_idx ON translations
            USING hnsw ((embedding::halfvec(1024)) halfvec_cosine_ops) WHERE status = 'released'
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX translations_embedding_idx; DROP INDEX passages_embedding_idx")
