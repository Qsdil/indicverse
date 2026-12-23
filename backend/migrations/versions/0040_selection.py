"""Add the data of the candidate rule selection.

The area settings, the embeddings of nodes, the search key of nodes, and the rank weights.

Revision ID: 0040
Revises: 0039
"""

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


# The words of the label and of the lines of an item. The column follows the data.
def _line(name: str) -> str:
    return f"coalesce(' ' || nullif(data->'{name}'->>'text', 'Not stated'), '')"


_LINES = " || ".join(_line(name) for name in ("what", "when", "condition", "do", "note"))
# IAST letters lose their marks, as in text_key. So "Kṛṣṇa" and "Krsna" have one key. A letter
# and its mark can be two characters. translate removes a mark that has no partner in the list.
_MARKS = "\u0301\u0303\u0304\u0307\u0323"
_SEARCH_KEY = (
    f"translate(lower(label || {_LINES}), 'āīūṛṝḷḹṅñṭḍṇśṣḥṃṁ{_MARKS}', 'aiurrllnntdnsshmm')"
)


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE nodes ADD COLUMN search_key text
            GENERATED ALWAYS AS ({_SEARCH_KEY}) STORED;
        CREATE INDEX nodes_search_trgm_idx ON nodes USING gin (search_key gin_trgm_ops)
            WHERE type = 'rule';
        CREATE TABLE node_embeddings (
            node_item_id uuid NOT NULL,
            version integer NOT NULL,
            embedding vector(1024) NOT NULL,
            PRIMARY KEY (node_item_id, version),
            FOREIGN KEY (node_item_id, version) REFERENCES nodes (item_id, version)
                ON DELETE CASCADE
        );
        CREATE TABLE area_settings (
            area varchar(30) PRIMARY KEY,
            public boolean NOT NULL DEFAULT false,
            test_run_id uuid,
            updated_by uuid REFERENCES users(id),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        INSERT INTO area_settings (area, public) VALUES
            ('gita_yoga', true), ('mathematics', false), ('jyotisha', false),
            ('mantra_tantra', false);
        INSERT INTO adapt_params (name, value, reason) VALUES
            ('rank.text', 1.0, 'initial value'),
            ('rank.embed', 1.0, 'initial value'),
            ('rank.graph', 1.0, 'initial value')
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM adapt_params WHERE name IN ('rank.text', 'rank.embed', 'rank.graph');
        DROP TABLE area_settings;
        DROP TABLE node_embeddings;
        ALTER TABLE nodes DROP COLUMN search_key
        """
    )
