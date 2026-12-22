"""Add the dictionaries and their entries.

Revision ID: 0034
Revises: 0033
"""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE dictionaries (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            code varchar(50) NOT NULL UNIQUE,
            title text NOT NULL,
            licence_note text NOT NULL CHECK (btrim(licence_note) <> ''),
            created_by uuid NOT NULL REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE dictionary_entries (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            dictionary_id uuid NOT NULL REFERENCES dictionaries(id),
            headword_dev text NOT NULL,
            key_slp1 text NOT NULL CHECK (key_slp1 <> ''),
            grammar text NOT NULL,
            senses jsonb NOT NULL,
            line integer NOT NULL
        );
        CREATE UNIQUE INDEX dictionaries_code_lower_idx ON dictionaries (lower(code));
        CREATE INDEX dictionary_entries_key_idx ON dictionary_entries (key_slp1);
        CREATE INDEX dictionary_entries_dictionary_idx ON dictionary_entries (dictionary_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE dictionary_entries; DROP TABLE dictionaries")
