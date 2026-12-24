"""Add the data of the procedures.

The search key of a rule gets the texts of its steps. A purge and the outbox of the Neo4j copy also
find the lines of the steps. The area `ayurveda` is new, and `jyotisha` and `mathematics` become
public (Ruling K89).

Revision ID: 0054
Revises: 0053
"""

from alembic import op
from sqlalchemy import text

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


# As in the migration 0040.
def _line(name: str) -> str:
    return f"coalesce(' ' || nullif(data->'{name}'->>'text', 'Not stated'), '')"


_LINES = " || ".join(_line(name) for name in ("what", "when", "condition", "do", "note"))
_MARKS = "\u0301\u0303\u0304\u0307\u0323"


def _search_key(lines: str) -> str:
    return (
        f"ALTER TABLE nodes DROP COLUMN search_key, ADD COLUMN search_key text GENERATED ALWAYS AS"
        f" (translate(lower(label || {lines}), 'āīūṛṝḷḹṅñṭḍṇśṣḥṃṁ{_MARKS}', 'aiurrllnntdnsshmm'))"
        f" STORED;"
        f" CREATE INDEX nodes_search_trgm_idx ON nodes USING gin (search_key gin_trgm_ops)"
        f" WHERE type = 'rule'"
    )


# A generated column can have no subquery. So a function joins the texts.
_PROCEDURE_TEXT = """
CREATE FUNCTION procedure_text(data jsonb) RETURNS text LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce(string_agg(' ' || (line #>> '{}'), '' ORDER BY part, place), '')
    FROM (
        SELECT 1, * FROM jsonb_path_query(data, '$.purpose.text')
            WITH ORDINALITY AS found (line, place)
        UNION ALL SELECT 2, * FROM jsonb_path_query(data, '$.materials[*].text')
            WITH ORDINALITY AS found (line, place)
        UNION ALL SELECT 3, * FROM jsonb_path_query(data, '$.steps[*].*.text')
            WITH ORDINALITY AS found (line, place)
    ) AS lines (part, line, place)
    WHERE line #>> '{}' <> 'Not stated'
$$
"""

# Each change of a function: the old part, and the new part.
_PURGE = [
    (
        """
            ELSIF jsonb_typeof(draft.rule->(change->>'line')) = 'object' THEN""",
        """
            ELSIF change->>'line' ~ '^materials[.][0-9]+$' THEN
                draft.rule := jsonb_set(draft.rule, ARRAY['materials',
                    (split_part(change->>'line', '.', 2)::integer - 1)::text, 'text'],
                    to_jsonb(gone), false);
            ELSIF change->>'line' LIKE 'steps.%' THEN
                -- The place has the id of the step, because a person can move a step.
                draft.rule := coalesce((
                    SELECT jsonb_set(draft.rule, ARRAY['steps', (place - 1)::text,
                        split_part(change->>'line', '.', 3), 'text'], to_jsonb(gone), false)
                    FROM jsonb_array_elements(draft.rule->'steps') WITH ORDINALITY
                        AS found (step, place)
                    WHERE step->>'id' = split_part(change->>'line', '.', 2) LIMIT 1
                ), draft.rule);
            ELSIF jsonb_typeof(draft.rule->(change->>'line')) = 'object' THEN""",
    ),
    (
        "FROM nodes, jsonb_each(data) AS found (name, line)",
        "FROM nodes, jsonb_path_query(data, '$.**') AS line",
    ),
]
_OUTBOX = [
    (
        "FROM nodes, jsonb_each(nodes.data) AS found (name, line), passages",
        "FROM nodes, jsonb_path_query(nodes.data, '$.**.passage_item_id') AS line, passages",
    ),
    ("AND line->>'passage_item_id' = passages", "AND line #>> '{}' = passages"),
]


def _replace(function: str, changes: list[tuple[str, str]]) -> None:
    """Change some parts of a function. The owner and the permissions stay."""
    connection = op.get_bind()
    query = text("SELECT pg_get_functiondef(CAST(:name AS regproc))")
    body = connection.execute(query, {"name": function}).scalar_one()
    for old, new in changes:
        if body.count(old) != 1:
            raise RuntimeError(f"The function {function} does not have the expected text.")
        body = body.replace(old, new)
    connection.exec_driver_sql(body.replace("%", "%%"))


def _back(changes: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(new, old) for old, new in changes]


def upgrade() -> None:
    op.execute(_PROCEDURE_TEXT)
    op.execute(_search_key(f"{_LINES} || procedure_text(data)"))
    _replace("purge_reference", _PURGE)
    _replace("add_release_outbox_rows", _OUTBOX)
    op.execute(
        """
        INSERT INTO area_settings (area, public) VALUES ('ayurveda', true);
        UPDATE area_settings SET public = true WHERE area IN ('jyotisha', 'mathematics')
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE area_settings SET public = false
            WHERE area IN ('jyotisha', 'mathematics') AND test_run_id IS NULL;
        DELETE FROM area_settings WHERE area = 'ayurveda'
        """
    )
    _replace("add_release_outbox_rows", _back(_OUTBOX))
    _replace("purge_reference", _back(_PURGE))
    op.execute(_search_key(_LINES))
    op.execute("DROP FUNCTION procedure_text(jsonb)")
