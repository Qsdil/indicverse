"""Add the outbox of the Neo4j copy.

Triggers add a row for each change that can change the public graph. A row has no content.

Revision ID: 0050
Revises: 0049
"""

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

_TABLE = """
CREATE TABLE outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind varchar(10) NOT NULL CHECK (kind IN ('node', 'link')),
    item_id uuid NOT NULL,
    version integer NOT NULL,
    op varchar(10) NOT NULL CHECK (op IN ('insert', 'update', 'delete')),
    created_at timestamptz NOT NULL DEFAULT now(),
    done_at timestamptz
);
CREATE INDEX outbox_pending_idx ON outbox (id) WHERE done_at IS NULL;
CREATE INDEX outbox_done_idx ON outbox (done_at) WHERE done_at IS NOT NULL;
"""

_TRIGGERS = """
CREATE FUNCTION add_outbox_row() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    changed record;
BEGIN
    IF TG_OP = 'DELETE' THEN
        changed := OLD;
    ELSE
        changed := NEW;
    END IF;
    INSERT INTO outbox (kind, item_id, version, op)
        VALUES (TG_ARGV[0], changed.item_id, changed.version, lower(TG_OP));
    RETURN NULL;
END
$$;
CREATE TRIGGER nodes_outbox AFTER INSERT OR UPDATE OR DELETE ON nodes
    FOR EACH ROW EXECUTE FUNCTION add_outbox_row('node');
CREATE TRIGGER links_outbox AFTER INSERT OR UPDATE OR DELETE ON links
    FOR EACH ROW EXECUTE FUNCTION add_outbox_row('link');

-- The copy does not have the words of a passage that is not public. So a change of the passage
-- changes the items that cite it.
CREATE FUNCTION add_passage_outbox_rows() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO outbox (kind, item_id, version, op)
        SELECT 'node', item_id, version, 'update' FROM nodes
        WHERE library = 'shared' AND status IN ('released', 'stale')
            AND data::text LIKE '%' || NEW.item_id || '%';
    RETURN NULL;
END
$$;
CREATE TRIGGER passages_outbox AFTER UPDATE OF status ON passages
    FOR EACH ROW WHEN ((OLD.status = 'released') IS DISTINCT FROM (NEW.status = 'released'))
    EXECUTE FUNCTION add_passage_outbox_rows();

-- A release that is not valid removes its items from the answers, with no change of their rows.
CREATE FUNCTION add_release_outbox_rows() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO outbox (kind, item_id, version, op)
        SELECT 'node', item_id, version, 'update' FROM nodes WHERE release_id = NEW.id
        UNION ALL
        SELECT 'link', item_id, version, 'update' FROM links WHERE release_id = NEW.id
        UNION ALL
        SELECT DISTINCT 'node', nodes.item_id, nodes.version, 'update'
            FROM nodes, jsonb_each(nodes.data) AS found (name, line), passages
            WHERE nodes.library = 'shared' AND nodes.status IN ('released', 'stale')
                AND line->>'passage_item_id' = passages.item_id::text
                AND passages.release_id = NEW.id;
    RETURN NULL;
END
$$;
CREATE TRIGGER releases_outbox AFTER UPDATE OF valid ON releases
    FOR EACH ROW WHEN (OLD.valid IS DISTINCT FROM NEW.valid)
    EXECUTE FUNCTION add_release_outbox_rows();
"""


def upgrade() -> None:
    op.execute(_TABLE)
    op.execute(_TRIGGERS)


def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER releases_outbox ON releases;
        DROP FUNCTION add_release_outbox_rows();
        DROP TRIGGER passages_outbox ON passages;
        DROP FUNCTION add_passage_outbox_rows();
        DROP TRIGGER links_outbox ON links;
        DROP TRIGGER nodes_outbox ON nodes;
        DROP FUNCTION add_outbox_row();
        DROP TABLE outbox
        """
    )
