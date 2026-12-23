"""Add the bin, the blocked references, the notifications, and the purge.

The purge is one function with the rights of its owner (Ruling K7). It clears only an item that is
in the bin, and the rows that refer to it. It examines no role: the service does that.

Revision ID: 0049
Revises: 0048
"""

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

_STATUSES = (
    "'draft', 'approved', 'released', 'rejected', 'disputed', 'stale', 'suspended', 'replaced'"
)
_TRIGGERS = (
    "'source_changed', 'new_text', 'corrected_text', 'expert_note', 'feedback', 'failed_test'"
)

_TABLES = """
CREATE TABLE bin (
    id uuid PRIMARY KEY,
    item_type varchar(20) NOT NULL CHECK (item_type IN ('passage', 'translation', 'commentary')),
    item_id uuid NOT NULL,
    ref text NOT NULL,
    area varchar(30) NOT NULL,
    reason text NOT NULL,
    -- The impact and the restore data have ids, codes, and statuses. They have no text.
    impact jsonb NOT NULL,
    restore jsonb NOT NULL,
    deleted_by uuid NOT NULL REFERENCES users(id),
    deleted_at timestamptz NOT NULL DEFAULT now(),
    restored_by uuid REFERENCES users(id),
    restored_at timestamptz,
    restore_reason text,
    purged_by uuid REFERENCES users(id),
    purged_at timestamptz,
    CHECK (restored_at IS NULL OR purged_at IS NULL)
);
CREATE UNIQUE INDEX bin_one_open_idx ON bin (item_type, item_id) WHERE restored_at IS NULL;
CREATE TABLE blocked_references (
    id uuid PRIMARY KEY,
    bin_id uuid NOT NULL UNIQUE REFERENCES bin(id),
    source_id uuid NOT NULL REFERENCES sources(id),
    item_type varchar(20) NOT NULL,
    ref text NOT NULL,
    -- The hash of the text key of each version.
    text_hashes varchar(64)[] NOT NULL,
    -- A person permits a corrected text. The old text stays blocked.
    allowed_by uuid REFERENCES users(id),
    allowed_at timestamptz
);
CREATE INDEX blocked_references_ref_idx ON blocked_references (source_id, ref);
CREATE TABLE notifications (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind varchar(30) NOT NULL,
    data jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX notifications_user_idx ON notifications (user_id, created_at DESC);
"""

# The personal items of a user go away with the user (Ruling K58). A cascade is not sufficient,
# because the check of nodes.created_by can come before it.
_USER = """
CREATE FUNCTION delete_personal_nodes() RETURNS trigger LANGUAGE plpgsql
SET search_path = public, pg_temp AS $$
BEGIN
    DELETE FROM links USING nodes
        WHERE nodes.owner_id = OLD.id AND nodes.item_id IN (from_item_id, to_item_id);
    -- The embeddings and the updates of a node have a cascade.
    DELETE FROM nodes WHERE owner_id = OLD.id;
    RETURN OLD;
END
$$;
CREATE TRIGGER users_delete_personal_nodes BEFORE DELETE ON users
    FOR EACH ROW EXECUTE FUNCTION delete_personal_nodes();
"""

_HELPERS = """
-- Two texts with a difference only in the case, the spaces, and the punctuation have one key.
CREATE FUNCTION purge_key(value text) RETURNS text LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog, pg_temp AS $$
    SELECT btrim(regexp_replace(
        lower(normalize(value, NFC)), '[[:space:][:punct:]।॥“”‘’–—…]+', ' ', 'g'))
$$;

-- Tell if a text is one of the removed texts, has one in it, or is a long part of one.
CREATE FUNCTION purge_match(value text, keys text[]) RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path = public, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM purge_key(value) AS own, unnest(keys) AS key
        WHERE key <> '' AND (
            own = key
            OR (char_length(key) >= 12 AND strpos(own, key) > 0)
            OR (char_length(own) >= 20 AND strpos(key, own) > 0)
        )
    )
$$;

-- Replace each removed text in a JSON value, and each line that tells what a passage says.
CREATE FUNCTION purge_json(value jsonb, keys text[], passages text[]) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = public, pg_temp AS $$
BEGIN
    CASE jsonb_typeof(value)
    WHEN 'string' THEN
        RETURN CASE WHEN purge_match(value #>> '{}', keys)
            THEN '"reference removed"'::jsonb ELSE value END;
    WHEN 'array' THEN
        RETURN (SELECT coalesce(jsonb_agg(purge_json(item, keys, passages) ORDER BY place), '[]')
            FROM jsonb_array_elements(value) WITH ORDINALITY AS found (item, place));
    WHEN 'object' THEN
        IF value->>'passage_item_id' = ANY (passages)
            AND value->>'label' IN ('TEXT', 'COMMENTATOR') THEN
            RETURN value || '{"text": "reference removed", "label": "INFERENCE",
                "passage_item_id": null}'::jsonb;
        END IF;
        RETURN (SELECT coalesce(jsonb_object_agg(name, purge_json(item, keys, passages)), '{}')
            FROM jsonb_each(value) AS found (name, item));
    ELSE
        RETURN value;
    END CASE;
END
$$;

-- Remove some lines from the text of a page. The other lines stay.
CREATE FUNCTION purge_lines(value text, lines text[]) RETURNS text LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog, pg_temp AS $$
    SELECT CASE WHEN value IS NULL OR NOT bool_or(line = ANY (lines)) THEN value ELSE coalesce(
        string_agg(line, E'\\n' ORDER BY place) FILTER (WHERE line <> ALL (lines)), '') END
    FROM regexp_split_to_table(value, E'\\r\\n|\\r|\\n') WITH ORDINALITY AS found (line, place)
$$;
"""

_PURGE = """
CREATE FUNCTION purge_reference(p_type text, p_item_id uuid, p_keys text[], p_lines text[])
RETURNS text[] LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, personal, pg_temp AS $$
DECLARE
    gone CONSTANT text := 'reference removed';
    -- The passage, or the passage of the translation or the commentary.
    source uuid;
    source_ref text;
    -- The passages whose lines go away. A line does not cite a translation.
    passages_gone text[] := '{}';
    texts uuid[];
    items uuid[];
    answer_ids uuid[];
    page_ids uuid[];
    lost text[] := '{}';
    -- The keys of the lines that tell what the passage says.
    lines_gone text[];
    node nodes%ROWTYPE;
    draft forge_drafts%ROWTYPE;
    change jsonb;
    new_data jsonb;
    new_label text;
BEGIN
    IF p_type = 'passage' THEN
        SELECT item_id INTO source FROM passages
            WHERE item_id = p_item_id AND status = 'deleted' LIMIT 1;
        passages_gone := ARRAY[p_item_id::text];
    ELSIF p_type = 'translation' THEN
        SELECT passage_item_id INTO source FROM translations
            WHERE item_id = p_item_id AND status = 'deleted' LIMIT 1;
    ELSIF p_type = 'commentary' THEN
        SELECT passage_item_id INTO source FROM commentaries
            WHERE item_id = p_item_id AND status = 'deleted' LIMIT 1;
    END IF;
    IF source IS NULL OR NOT EXISTS (
        SELECT 1 FROM bin WHERE item_type = p_type AND item_id = p_item_id
            AND restored_at IS NULL AND purged_at IS NULL
    ) THEN
        RAISE EXCEPTION 'The item is not in the bin.';
    END IF;
    p_keys := ARRAY(
        SELECT DISTINCT purge_key(value) FROM unnest(p_keys) AS value WHERE purge_key(value) <> '');
    SELECT ref INTO source_ref FROM passages WHERE item_id = source ORDER BY version LIMIT 1;

    -- The texts. A passage takes its translations and its commentaries with it.
    texts := ARRAY[p_item_id];
    IF p_type = 'passage' THEN
        texts := texts
            || ARRAY(SELECT DISTINCT item_id FROM translations WHERE passage_item_id = p_item_id)
            || ARRAY(SELECT DISTINCT item_id FROM commentaries WHERE passage_item_id = p_item_id);
        UPDATE passages SET padas = '[]', text_dev = '', iast = '', key_slp1 = '',
            change_reason = NULL, embedding = NULL, status = 'purged'
            WHERE item_id = p_item_id;
    END IF;
    UPDATE translations SET text = '', key_norm = '', embedding = NULL, status = 'purged'
        WHERE item_id = ANY (texts);
    UPDATE commentaries SET text = '', key_norm = '', embedding = NULL, status = 'purged'
        WHERE item_id = ANY (texts);
    UPDATE approvals SET note = NULL FROM review_items
        WHERE review_items.id = review_item_id AND review_items.item_id = ANY (texts);

    -- The pages of the passage. The verses of the other passages on these pages stay.
    page_ids := ARRAY(SELECT page_id FROM passage_pages WHERE passage_item_id = source);
    UPDATE pages SET text_layer = purge_lines(text_layer, p_lines) WHERE id = ANY (page_ids);
    UPDATE ocr_runs SET text = purge_lines(text, p_lines), lines = (
            SELECT coalesce(jsonb_agg(line ORDER BY place), '[]')
            FROM jsonb_array_elements(lines) WITH ORDINALITY AS found (line, place)
            WHERE line->>'text' <> ALL (p_lines)
        ) WHERE page_id = ANY (page_ids);
    UPDATE text_versions SET text = purge_lines(text, p_lines),
        reason = CASE WHEN purge_match(reason, p_keys) THEN gone ELSE reason END
        WHERE page_id = ANY (page_ids);

    -- The drafts of all the users. They come before the items, because a store can make an item
    -- from a draft while this function waits for its lock.
    FOR draft IN SELECT * FROM forge_drafts WHERE source = ANY (passage_item_ids)
        ORDER BY id FOR UPDATE
    LOOP
        draft.claims := purge_json(draft.claims, p_keys, passages_gone);
        draft.rule := purge_json(draft.rule, p_keys, passages_gone);
        -- A line that lost the passage before has no id now. The list of the changes names it.
        FOR change IN SELECT * FROM jsonb_array_elements(draft.line_changes) LOOP
            CONTINUE WHEN change->>'passage_item_id' IS NULL
                OR change->>'passage_item_id' <> ALL (passages_gone);
            IF change->>'line' ~ '^claims[.][0-9]+$' THEN
                draft.claims := jsonb_set(draft.claims,
                    ARRAY[(split_part(change->>'line', '.', 2)::integer - 1)::text, 'text'],
                    to_jsonb(gone), false);
            ELSIF jsonb_typeof(draft.rule->(change->>'line')) = 'object' THEN
                draft.rule := jsonb_set(
                    draft.rule, ARRAY[change->>'line', 'text'], to_jsonb(gone), false);
            END IF;
        END LOOP;
        UPDATE forge_drafts SET
            claims = draft.claims,
            rule = draft.rule,
            label = CASE WHEN purge_match(label, p_keys) THEN gone ELSE label END,
            doubts = purge_json(doubts, p_keys, passages_gone),
            counter_cases = purge_json(counter_cases, p_keys, passages_gone),
            questions = purge_json(questions, p_keys, passages_gone),
            expert_note = CASE WHEN purge_match(expert_note, p_keys)
                THEN gone ELSE expert_note END,
            -- A text that the LLM or a person wrote for the old content is out of date.
            revision = revision + 1
            WHERE id = draft.id;
    END LOOP;

    -- The knowledge items that cite the passage now, or that cited it in an old version.
    items := ARRAY(
        SELECT item_id FROM nodes WHERE data::text LIKE '%' || source || '%'
        UNION SELECT rule_item_id FROM rule_updates
            WHERE evidence->>'passage_item_id' = source::text
    );
    lines_gone := ARRAY(
        SELECT DISTINCT purge_key(line->>'text') FROM nodes, jsonb_each(data) AS found (name, line)
            WHERE item_id = ANY (items) AND line->>'passage_item_id' = ANY (passages_gone)
            AND line->>'text' NOT IN ('Not stated', gone)
    );
    FOR node IN SELECT * FROM nodes WHERE item_id = ANY (items) ORDER BY item_id, version LOOP
        new_data := purge_json(node.data, p_keys, passages_gone);
        new_label := CASE WHEN purge_match(node.label, p_keys) THEN gone ELSE node.label END;
        IF new_data <> node.data OR new_label <> node.label THEN
            -- The signature of a released version does not agree now. So this version ends.
            UPDATE nodes SET data = new_data, label = new_label,
                status = CASE WHEN release_id IS NOT NULL THEN 'purged'
                    -- The approval was for the old content.
                    WHEN library = 'shared' AND status = 'approved' THEN 'replaced'
                    ELSE status END
                WHERE id = node.id;
            DELETE FROM node_embeddings
                WHERE node_item_id = node.item_id AND version = node.version;
            IF node.release_id IS NOT NULL AND node.status IN ('released', 'stale') THEN
                lost := lost || node.code;
            END IF;
        END IF;
        UPDATE nodes SET reason = gone WHERE id = node.id AND purge_match(reason, p_keys);
    END LOOP;
    UPDATE rule_updates SET
        evidence = purge_json(CASE
            WHEN evidence->>'passage_item_id' = ANY (passages_gone) AND evidence ? 'text'
            THEN evidence || jsonb_build_object('text', gone) ELSE evidence END,
            p_keys, passages_gone),
        reason = CASE WHEN purge_match(reason, p_keys) THEN gone ELSE reason END
        WHERE rule_item_id = ANY (items);
    UPDATE approvals SET note = gone FROM review_items
        WHERE review_items.id = review_item_id AND purge_match(note, p_keys) AND (
            review_items.item_id = ANY (items)
            OR review_items.item_id IN (
                SELECT item_id FROM text_versions WHERE page_id = ANY (page_ids)));

    -- The answers, with the words of the LLM.
    answer_ids := ARRAY(SELECT id FROM answers WHERE body::text LIKE ANY (
        SELECT '%' || id || '%' FROM unnest(items || source) AS id));
    UPDATE answers SET
        body = purge_json(body || '{"explanation": []}', p_keys, passages_gone)
        WHERE id = ANY (answer_ids);
    UPDATE situations SET
        query = CASE WHEN purge_match(query, p_keys) THEN gone ELSE query END,
        facts = purge_json(facts, p_keys, passages_gone)
        WHERE id IN (SELECT situation_id FROM answers WHERE id = ANY (answer_ids));
    UPDATE consented_answers SET query = gone
        WHERE source_ref = ANY (refs) AND purge_match(query, p_keys);
    -- A result names the rules and the passages of its answer. An old result names only those of
    -- the rules that applied, so for it the text of each line decides.
    UPDATE test_results SET actual = purge_json(CASE
        WHEN actual->'refs' ? source_ref OR actual->'passages' ? source_ref
            OR actual->'passage_ids' ? source::text
            OR actual->'rule_ids' ?| items::text[] OR actual->'applied' ?| items::text[]
            OR (NOT actual ? 'rule_ids' AND EXISTS (
                SELECT 1 FROM unnest(lines_gone) AS key
                WHERE (char_length(key) >= 12 AND strpos(purge_key(actual->>'answer'), key) > 0)
                OR key IN (SELECT purge_key(line)
                    FROM regexp_split_to_table(actual->>'answer', E'\\n') AS line)))
        THEN actual || jsonb_build_object('answer', gone) ELSE actual END,
        p_keys, passages_gone)
        WHERE actual ? 'answer';

    UPDATE bin SET reason = gone WHERE item_id = ANY (texts) AND purge_match(reason, p_keys);
    UPDATE bin SET restore_reason = gone
        WHERE item_id = ANY (texts) AND purge_match(restore_reason, p_keys);
    UPDATE notifications SET data = purge_json(data, p_keys, passages_gone)
        WHERE data->>'item_id' = ANY (texts::text[]);
    RETURN lost;
END
$$;
REVOKE ALL ON FUNCTION purge_reference(text, uuid, text[], text[]) FROM PUBLIC;
"""


def _checks(statuses: str, triggers: str) -> str:
    return f"""
        ALTER TABLE nodes DROP CONSTRAINT nodes_status_check,
            ADD CONSTRAINT nodes_status_check CHECK (status IN ({statuses}));
        ALTER TABLE rule_updates DROP CONSTRAINT rule_updates_trigger_check,
            ADD CONSTRAINT rule_updates_trigger_check CHECK (trigger IN ({triggers}));
    """


def upgrade() -> None:
    op.execute(_checks(f"{_STATUSES}, 'purged'", f"{_TRIGGERS}, 'reference_removed'"))
    for part in (_TABLES, _USER, _HELPERS, _PURGE):
        op.execute(part)


def downgrade() -> None:
    # With a purged item or a removed reference, the old CHECK refuses the row. The downgrade stops.
    op.execute(
        """
        DROP FUNCTION purge_reference(text, uuid, text[], text[]);
        DROP FUNCTION purge_lines(text, text[]);
        DROP FUNCTION purge_json(jsonb, text[], text[]);
        DROP FUNCTION purge_match(text, text[]);
        DROP FUNCTION purge_key(text);
        DROP TRIGGER users_delete_personal_nodes ON users;
        DROP FUNCTION delete_personal_nodes();
        DROP TABLE notifications;
        DROP TABLE blocked_references;
        DROP TABLE bin
        """
    )
    op.execute(_checks(_STATUSES, _TRIGGERS))
