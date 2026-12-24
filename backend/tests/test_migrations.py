import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.ocr.service import job_of_page
from app.modules.search.normalize import to_key
from tests.conftest import TEST_DATABASE_URL

BACKEND_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def empty_database():
    """Make a separate database. A downgrade must not change the database of the other tests."""
    url = make_url(TEST_DATABASE_URL)
    name = f"jg_migrations_{uuid.uuid4().hex[:8]}"
    server = create_engine(url, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    engine = create_engine(url.set(database=name))
    yield engine
    engine.dispose()
    with server.connect() as connection:
        connection.execute(text(f'DROP DATABASE "{name}"'))
    server.dispose()


def _alembic(engine, *arguments):
    url = engine.url.render_as_string(hide_password=False)
    result = subprocess.run(
        [Path(sys.executable).parent / "alembic", *arguments],
        cwd=BACKEND_DIR,
        env={**os.environ, "JG_DATABASE_URL": url},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def _add_audit_row(connection):
    connection.execute(
        text(
            "INSERT INTO audit_log (at, action, target_type, target_id, prev_hash, row_hash) "
            "VALUES (now(), 'a', 'b', 'c', 'd', 'e')"
        )
    )


def test_the_security_migrations_go_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0014")
    with engine.begin() as connection:
        _add_audit_row(connection)
        connection.execute(
            text("INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x')")
        )

    _alembic(engine, "upgrade", "head")
    with pytest.raises(DBAPIError, match="cannot be changed or deleted"):
        with engine.begin() as connection:
            connection.execute(text("TRUNCATE audit_log"))
    with engine.begin() as connection:
        connection.execute(text("UPDATE users SET totp_last_step = 59000000"))
        connection.execute(text("INSERT INTO login_attempts (key_hash, failures) VALUES ('k', 1)"))

    _alembic(engine, "downgrade", "0014")
    inspector = inspect(engine)
    assert "login_attempts" not in inspector.get_table_names()
    assert "totp_last_step" not in {column["name"] for column in inspector.get_columns("users")}
    with engine.begin() as connection:
        assert connection.execute(text("SELECT email FROM users")).scalar_one() == "a"
        with pytest.raises(DBAPIError), connection.begin_nested():
            connection.execute(text("DELETE FROM audit_log"))
        connection.execute(text("TRUNCATE audit_log"))

    _alembic(engine, "upgrade", "head")


def test_the_storage_paths_become_relative(empty_database, monkeypatch):
    engine = empty_database
    monkeypatch.setenv("JG_STORAGE_DIR", "/new/files")
    digests = ["ab" + "0" * 62, "cd" + "1" * 62]
    _alembic(engine, "upgrade", "0016")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sources (code, title_en, period, area) VALUES ('S', 'S', 'a', 'b');"
                "INSERT INTO editions (source_id, code, title) SELECT id, 'E', 'E' FROM sources"
            )
        )
        add = text(
            "INSERT INTO files (edition_id, file_name, sha256, mime, size, storage_path) "
            "SELECT id, 'a', :digest, 'text/plain', 1, :path FROM editions"
        )
        for digest, root in zip(digests, ("/data/files/", "files/"), strict=True):
            path = f"{root}{digest[:2]}/{digest}"
            connection.execute(add, {"digest": digest, "path": path})

    def paths():
        with engine.connect() as connection:
            query = text("SELECT storage_path FROM files ORDER BY sha256")
            return connection.execute(query).scalars().all()

    relative = [f"{digest[:2]}/{digest}" for digest in digests]
    _alembic(engine, "upgrade", "0017")
    assert paths() == relative
    _alembic(engine, "downgrade", "0016")
    assert paths() == [f"/new/files/{path}" for path in relative]
    _alembic(engine, "upgrade", "0017")
    assert paths() == relative


def test_the_keys_get_the_vedic_letter(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0017")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sources (code, title_en, period, area) VALUES ('S', 'S', 'a', 'b');"
                "INSERT INTO editions (source_id, code, title) SELECT id, 'E', 'E' FROM sources;"
                "INSERT INTO passages"
                " (item_id, version, edition_id, ref, padas, text_dev, iast, key_slp1, status)"
                " SELECT gen_random_uuid(), 1, id, ref, '[]', dev, '', key, 'draft'"
                " FROM editions, (VALUES ('1', 'अग्निमीळे', 'agMimIe'), ('2', 'राम', 'old'),"
                " ('3', 'इ\u0934ा', 'iA'))"
                " AS new (ref, dev, key)"
            )
        )

    def keys():
        with engine.connect() as connection:
            query = text("SELECT key_slp1 FROM passages ORDER BY ref")
            return connection.execute(query).scalars().all()

    _alembic(engine, "upgrade", "0018")
    # U+0934 is one character. The letter "ळ" is not a part of it.
    assert keys() == [to_key("अग्निमीळे"), "old", "iLA"]
    assert "L" in keys()[0]
    _alembic(engine, "downgrade", "0017")
    assert keys() == [to_key("अग्निमीळे").replace("L", ""), "old", "iA"]
    _alembic(engine, "upgrade", "0018")
    assert keys() == [to_key("अग्निमीळे"), "old", "iLA"]


def test_the_limit_of_the_meaning_search_goes_up_down_and_up(empty_database):
    engine = empty_database

    def row():
        with engine.connect() as connection:
            query = "SELECT value, version, reason FROM adapt_params WHERE name = :name"
            return tuple(connection.execute(text(query), {"name": "quote.semantic_min"}).one())

    measured = (0.72, 2, "measured with 26 paraphrases and 26 misattributed quotes")
    _alembic(engine, "upgrade", "0018")
    assert row() == (0.8, 1, "initial value")
    _alembic(engine, "upgrade", "0019")
    assert row() == measured
    _alembic(engine, "downgrade", "0018")
    assert row() == (0.8, 1, "initial value")
    _alembic(engine, "upgrade", "0019")
    assert row() == measured


@pytest.mark.parametrize("value", [0.75, 0.8])
def test_the_migration_keeps_a_limit_that_a_person_set(empty_database, value):
    engine = empty_database
    _alembic(engine, "upgrade", "0018")
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE adapt_params SET value = :value, version = 3, reason = 'selected'"
                " WHERE name = 'quote.semantic_min'"
            ),
            {"value": value},
        )
    for step in (("upgrade", "0019"), ("downgrade", "0018")):
        _alembic(engine, *step)
        with engine.connect() as connection:
            query = "SELECT value, version, reason FROM adapt_params WHERE name = :name"
            row = connection.execute(text(query), {"name": "quote.semantic_min"}).one()
        assert tuple(row) == (value, 3, "selected")


def test_the_meaning_index_goes_up_down_and_up(empty_database):
    def indexes():
        inspector = inspect(empty_database)
        return {
            index["name"]
            for table in ("passages", "translations")
            for index in inspector.get_indexes(table)
            if "embedding" in index["name"]
        }

    both = {"passages_embedding_idx", "translations_embedding_idx"}
    for target, command, expected in (
        ("0020", "upgrade", both),
        ("0019", "downgrade", set()),
        ("0020", "upgrade", both),
    ):
        _alembic(empty_database, command, target)
        assert indexes() == expected


def test_the_intake_tables_go_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0018")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sources (code, title_en, period, area) VALUES ('S', 'S', 'a', 'b');"
                "INSERT INTO editions (source_id, code, title) SELECT id, 'E', 'E' FROM sources;"
                "INSERT INTO files (edition_id, file_name, sha256, mime, size, storage_path)"
                " SELECT id, 'a', repeat('a', 64), 'text/plain', 1, 'aa/a' FROM editions;"
                "INSERT INTO jobs (type, payload) VALUES ('embed_items', '{}')"
            )
        )

    def jobs():
        query = "SELECT type, payload->>'file_id' FROM jobs ORDER BY type"
        with engine.connect() as connection:
            return [tuple(row) for row in connection.execute(text(query))]

    _alembic(engine, "upgrade", "0030")
    with engine.begin() as connection:
        query = "SELECT id, intake_status, kind, page_count FROM files"
        file_id, *values = connection.execute(text(query)).one()
        assert values == ["queued", None, None]
        connection.execute(
            text(
                "INSERT INTO pages (file_id, number, image_path, width, height, text_source)"
                " SELECT id, 1, 'x', 1, 1, 'ocr' FROM files"
            )
        )
    # A file from before this migration also gets its intake.
    assert jobs() == [("embed_items", None), ("intake_file", str(file_id))]

    _alembic(engine, "downgrade", "0018")
    inspector = inspect(engine)
    assert "pages" not in inspector.get_table_names()
    columns = {column["name"] for column in inspector.get_columns("files")}
    assert not columns & {"intake_status", "intake_error", "kind", "page_count"}
    assert jobs() == [("embed_items", None)]
    _alembic(engine, "upgrade", "head")


def _sql(query):
    return str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_the_ocr_table_goes_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0031")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sources (code, title_en, period, area) VALUES ('S', 'S', 'a', 'b');"
                "INSERT INTO editions (source_id, code, title) SELECT id, 'E', 'E' FROM sources;"
                "INSERT INTO files (edition_id, file_name, sha256, mime, size, storage_path)"
                " SELECT id, 'a', repeat('a', 64), 'text/plain', 1, 'aa/a' FROM editions;"
                "INSERT INTO pages (file_id, number, image_path, width, height, text_source)"
                " SELECT id, 1, 'x', 1, 1, 'ocr' FROM files;"
                "INSERT INTO ocr_runs"
                " (page_id, slot, engine, engine_version, text, confidence, lines)"
                " SELECT id, 'a', 'e', '1', '', 0, '[]' FROM pages;"
                "INSERT INTO jobs (type, payload) VALUES ('embed_items', '{}'), ('ocr_page', '{}')"
            )
        )
        with pytest.raises(DBAPIError, match="slot"), connection.begin_nested():
            connection.execute(text("UPDATE ocr_runs SET slot = 'c'"))

    # The search for the jobs of a page uses the index.
    with Session(engine) as session:
        session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = session.execute(text("EXPLAIN " + _sql(job_of_page(uuid.uuid4())))).scalars().all()
    assert "ix_jobs_ocr_page" in "\n".join(plan)

    _alembic(engine, "downgrade", "0030")
    assert "ocr_runs" not in inspect(engine).get_table_names()
    assert "ix_jobs_ocr_page" not in {row["name"] for row in inspect(engine).get_indexes("jobs")}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT type FROM jobs")).scalars().all() == ["embed_items"]
        assert connection.execute(text("SELECT count(*) FROM pages")).scalar_one() == 1
    _alembic(engine, "upgrade", "head")


def test_the_page_text_table_goes_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0032")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO sources (code, title_en, period, area) VALUES ('S', 'S', 'a', 'b');"
                "INSERT INTO editions (source_id, code, title) SELECT id, 'E', 'E' FROM sources;"
                "INSERT INTO files (edition_id, file_name, sha256, mime, size, storage_path)"
                " SELECT id, 'a', repeat('a', 64), 'text/plain', 1, 'aa/a' FROM editions;"
                "INSERT INTO pages (file_id, number, image_path, width, height, text_source)"
                " SELECT id, 1, 'x', 1, 1, 'ocr' FROM files;"
                "INSERT INTO text_versions (item_id, page_id, text, origin, version, created_by)"
                " SELECT gen_random_uuid(), pages.id, '', 'edited', 1, users.id FROM pages, users;"
                "INSERT INTO review_items (item_type, item_id, version, area, status, author_id)"
                " SELECT type, gen_random_uuid(), 1, 'b', status, id FROM users,"
                " (VALUES ('page_text', 'replaced'), ('passage', 'open')) AS new (type, status);"
                "INSERT INTO approvals (review_item_id, approver_id, role, decision)"
                " SELECT id, author_id, 'expert', 'add_detail' FROM review_items"
            )
        )
        for column in ("origin", "status"):
            with pytest.raises(DBAPIError, match=column), connection.begin_nested():
                connection.execute(text(f"UPDATE text_versions SET {column} = 'other'"))

    _alembic(engine, "downgrade", "0031")
    assert "text_versions" not in inspect(engine).get_table_names()
    with engine.begin() as connection:
        query = "SELECT item_type FROM approvals JOIN review_items i ON i.id = review_item_id"
        assert connection.execute(text(query)).scalars().all() == ["passage"]
        for change in ("item_type = 'page_text'", "status = 'replaced'"):
            with pytest.raises(DBAPIError, match="check"), connection.begin_nested():
                connection.execute(text(f"UPDATE review_items SET {change}"))
    _alembic(engine, "upgrade", "head")


def test_the_commentary_and_page_link_tables_go_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0033")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO sources (code, title_en, period, area) VALUES ('S', 'S', 'a', 'b');"
                "INSERT INTO editions (source_id, code, title) SELECT id, 'E', 'E' FROM sources;"
                "INSERT INTO files (edition_id, file_name, sha256, mime, size, storage_path)"
                " SELECT id, 'a', repeat('a', 64), 'text/plain', 1, 'aa/a' FROM editions;"
                "INSERT INTO pages (file_id, number, image_path, width, height, text_source)"
                " SELECT id, 1, 'x', 1, 1, 'ocr' FROM files;"
                "INSERT INTO passage_pages (passage_item_id, page_id, position)"
                " SELECT gen_random_uuid(), id, 1 FROM pages;"
                "INSERT INTO commentaries"
                " (item_id, passage_item_id, language, commentator, school, text, key_norm)"
                " VALUES (gen_random_uuid(), gen_random_uuid(), 'sa', 'c', 's', 't', 't');"
                "INSERT INTO review_items (item_type, item_id, version, area, status, author_id)"
                " SELECT type, gen_random_uuid(), 1, 'b', 'open', id FROM users,"
                " (VALUES ('commentary'), ('page_text'), ('passage')) AS new (type);"
                "INSERT INTO approvals (review_item_id, approver_id, role, decision)"
                " SELECT id, author_id, 'expert', 'add_detail' FROM review_items"
            )
        )
        # A passage has a page only one time.
        with pytest.raises(DBAPIError, match="passage_pages"), connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO passage_pages (passage_item_id, page_id, position)"
                    " SELECT passage_item_id, page_id, 2 FROM passage_pages"
                )
            )

    _alembic(engine, "downgrade", "0032")
    assert not {"commentaries", "passage_pages"} & set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        query = "SELECT item_type FROM approvals JOIN review_items i ON i.id = review_item_id"
        kept = connection.execute(text(query)).scalars().all()
        assert sorted(kept) == ["page_text", "passage"]
        with pytest.raises(DBAPIError, match="check"), connection.begin_nested():
            connection.execute(text("UPDATE review_items SET item_type = 'commentary'"))
    _alembic(engine, "upgrade", "head")


def test_the_dictionary_tables_go_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0034")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO dictionaries (code, title, licence_note, created_by)"
                " SELECT 'd', 'D', 'n', id FROM users;"
                "INSERT INTO dictionary_entries (dictionary_id, headword_dev, key_slp1, grammar,"
                " senses, line) SELECT id, 'w', 'w', 'g', '[\"s\"]', 2 FROM dictionaries"
            )
        )
        for bad in (
            "INSERT INTO dictionaries (code, title, licence_note, created_by)"
            " SELECT 'd', 'D', 'n', id FROM users",
            "INSERT INTO dictionaries (code, title, licence_note, created_by)"
            " SELECT 'D', 'D', 'n', id FROM users",
            "INSERT INTO dictionaries (code, title, licence_note, created_by)"
            " SELECT 'e', 'D', '  ', id FROM users",
            "UPDATE dictionary_entries SET key_slp1 = ''",
        ):
            with pytest.raises(DBAPIError), connection.begin_nested():
                connection.execute(text(bad))

    _alembic(engine, "downgrade", "0033")
    tables = set(inspect(engine).get_table_names())
    assert not {"dictionaries", "dictionary_entries"} & tables
    assert "commentaries" in tables
    _alembic(engine, "upgrade", "head")
    assert "dictionary_entries" in inspect(engine).get_table_names()


@pytest.mark.parametrize("old_head", ["0020", "0034"])
def test_a_database_at_an_old_head_goes_up_down_and_up(empty_database, old_head):
    """The two branches start at 0018. Each old head can go to the one head."""
    engine = empty_database
    head = ScriptDirectory(str(BACKEND_DIR / "migrations")).get_current_head()

    def state():
        with engine.connect() as connection:
            heads = connection.execute(text("SELECT version_num FROM alembic_version"))
            tables = set(inspect(engine).get_table_names())
            indexes = {index["name"] for index in inspect(engine).get_indexes("passages")}
            return (
                sorted(heads.scalars()),
                "dictionaries" in tables,
                "passages_embedding_idx" in indexes,
            )

    _alembic(engine, "upgrade", old_head)
    assert state() == ([old_head], old_head == "0034", old_head == "0020")
    _alembic(engine, "upgrade", "head")
    assert state() == ([head], True, True)
    # A downgrade below the join removes only the join. The two old heads stay.
    _alembic(engine, "downgrade", old_head)
    assert state() == (["0020", "0034"], True, True)
    _alembic(engine, "upgrade", "head")
    assert state() == ([head], True, True)


def test_the_issue_codes_column_goes_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0035")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO review_items (id, item_type, item_id, version, area, risk,"
                " required_approvals, status, author_id, created_at) SELECT gen_random_uuid(),"
                " 'passage', gen_random_uuid(), 1, 'gita_yoga', 'normal', 1, 'open', id, now()"
                " FROM users"
            )
        )

    def columns():
        return {column["name"] for column in inspect(engine).get_columns("review_items")}

    _alembic(engine, "upgrade", "0036")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT issue_codes FROM review_items")).scalar_one() == []
    _alembic(engine, "downgrade", "0035")
    assert "issue_codes" not in columns()
    _alembic(engine, "upgrade", "head")
    assert "issue_codes" in columns()


def test_the_safety_rules_table_goes_up_down_and_up(empty_database):
    engine = empty_database

    def count():
        with engine.connect() as connection:
            return connection.execute(text("SELECT count(*) FROM safety_rules")).scalar_one()

    _alembic(engine, "upgrade", "0037")
    rules = count()
    assert rules > 0
    _alembic(engine, "downgrade", "0036")
    assert "safety_rules" not in inspect(engine).get_table_names()
    _alembic(engine, "upgrade", "0037")
    assert count() == rules


def test_the_nodes_table_goes_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0038")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO review_items (item_type, item_id, version, area, author_id)"
                " SELECT 'node', gen_random_uuid(), 1, 'mathematics', id FROM users;"
                "INSERT INTO approvals (review_item_id, approver_id, role, decision)"
                " SELECT review_items.id, users.id, 'reviewer', 'add_detail'"
                " FROM review_items, users"
            )
        )
    _alembic(engine, "downgrade", "0037")
    assert "nodes" not in inspect(engine).get_table_names()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM review_items")).scalar_one() == 0
    _alembic(engine, "upgrade", "head")
    assert "nodes" in inspect(engine).get_table_names()


def test_the_links_table_goes_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0039")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO review_items (item_type, item_id, version, area, author_id)"
                " SELECT type, gen_random_uuid(), 1, 'mathematics', id FROM users,"
                " (VALUES ('link'), ('node')) AS new (type);"
                "INSERT INTO approvals (review_item_id, approver_id, role, decision)"
                " SELECT id, author_id, 'reviewer', 'add_detail' FROM review_items"
            )
        )
    _alembic(engine, "downgrade", "0038")
    assert "links" not in inspect(engine).get_table_names()
    with engine.connect() as connection:
        query = "SELECT item_type FROM approvals JOIN review_items i ON i.id = review_item_id"
        assert connection.execute(text(query)).scalars().all() == ["node"]
    _alembic(engine, "upgrade", "head")
    assert "links" in inspect(engine).get_table_names()


def test_the_selection_tables_go_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0039")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO nodes (item_id, type, code, label, data, area, created_by)"
                " SELECT gen_random_uuid(), 'rule', 'RULE-1', 'Kṛṣṇa', jsonb_build_object("
                "'what', jsonb_build_object('text', 'Not stated'),"
                "'do', jsonb_build_object('text', 'Act Now')), 'gita_yoga', id FROM users"
            )
        )

    def state():
        tables = set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            query = "SELECT count(*) FROM adapt_params WHERE name LIKE 'rank.%'"
            params = connection.execute(text(query)).scalar_one()
        return {"area_settings", "node_embeddings"} <= tables, params

    _alembic(engine, "upgrade", "0040")
    assert state() == (True, 3)
    with engine.connect() as connection:
        key = connection.execute(text("SELECT search_key FROM nodes")).scalar_one()
    # The rows of before get a key. It has no marks, and no "Not stated".
    assert key.split() == ["krsna", "act", "now"]
    _alembic(engine, "downgrade", "0039")
    assert state() == (False, 0)
    _alembic(engine, "upgrade", "0040")
    assert state() == (True, 3)


def test_the_situations_table_goes_up_down_and_up(empty_database):
    engine = empty_database

    def there():
        return "situations" in inspect(engine).get_table_names(schema="personal")

    _alembic(engine, "upgrade", "0041")
    assert there()
    _alembic(engine, "downgrade", "0040")
    assert not there()
    _alembic(engine, "upgrade", "head")
    assert there()


def test_the_safety_topics_go_up_down_and_up(empty_database):
    engine = empty_database

    def rules():
        with engine.connect() as connection:
            query = "SELECT version, count(*) FROM safety_rules GROUP BY version"
            return {version: count for version, count in connection.execute(text(query))}

    _alembic(engine, "upgrade", "0041")
    before = rules()
    assert set(before) == {1}
    _alembic(engine, "upgrade", "0042")
    after = rules()
    assert set(after) == {1, 2} and after[1] == before[1]
    # The table is locked again.
    with pytest.raises(DBAPIError, match="locked"), engine.begin() as connection:
        connection.execute(text("DELETE FROM safety_rules"))
    _alembic(engine, "downgrade", "0041")
    assert rules() == before
    with pytest.raises(DBAPIError, match="locked"), engine.begin() as connection:
        connection.execute(text("DELETE FROM safety_rules"))
    _alembic(engine, "upgrade", "0042")
    assert rules() == after


def test_the_answers_go_up_down_and_up(empty_database):
    engine = empty_database

    def there():
        inspector = inspect(engine)
        personal = inspector.get_table_names(schema="personal")
        return "answers" in personal, "answer_paths" in inspector.get_table_names()

    _alembic(engine, "upgrade", "0043")
    assert there() == (True, True)
    with engine.connect() as connection:
        paths = connection.execute(text("SELECT name, enabled FROM answer_paths")).all()
    assert paths == [("engine", True)]
    _alembic(engine, "downgrade", "0042")
    assert there() == (False, False)
    _alembic(engine, "upgrade", "head")
    assert there() == (True, True)


def test_the_test_sets_go_up_down_and_up(empty_database):
    engine = empty_database
    names = {"test_sets", "test_cases", "test_runs", "test_results"}

    def there():
        return names & set(inspect(engine).get_table_names())

    _alembic(engine, "upgrade", "0044")
    assert there() == names
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO test_sets (id, name, version, kind, locked, label)"
                " VALUES (gen_random_uuid(), 's', 1, 'engine', true, 'sample')"
            )
        )
    # A locked set does not stop the downgrade.
    _alembic(engine, "downgrade", "0043")
    assert there() == set()
    _alembic(engine, "upgrade", "head")
    assert there() == names


def test_the_new_wordings_of_abuse_go_up_down_and_up(empty_database):
    engine = empty_database

    def rules():
        with engine.connect() as connection:
            query = "SELECT version, count(*) FROM safety_rules GROUP BY version"
            return {version: count for version, count in connection.execute(text(query))}

    _alembic(engine, "upgrade", "0044")
    before = rules()
    _alembic(engine, "upgrade", "0045")
    after = rules()
    assert set(after) == {1, 2, 3} and after[3] > 0
    assert {version: after[version] for version in before} == before
    with pytest.raises(DBAPIError, match="locked"), engine.begin() as connection:
        connection.execute(text("DELETE FROM safety_rules"))
    _alembic(engine, "downgrade", "0044")
    assert rules() == before
    _alembic(engine, "upgrade", "0045")
    assert rules() == after


def test_the_forge_drafts_go_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0046")
    assert inspect(engine).has_table("forge_drafts", schema="personal")
    _alembic(engine, "downgrade", "0045")
    assert not inspect(engine).has_table("forge_drafts", schema="personal")
    _alembic(engine, "upgrade", "head")
    assert inspect(engine).has_table("forge_drafts", schema="personal")


def test_the_passage_versions_of_a_forge_draft_go_up_down_and_up(empty_database):
    engine = empty_database

    def there():
        columns = inspect(engine).get_columns("forge_drafts", schema="personal")
        return "passage_versions" in {column["name"] for column in columns}

    _alembic(engine, "upgrade", "0047")
    assert there()
    _alembic(engine, "downgrade", "0046")
    assert not there()
    _alembic(engine, "upgrade", "0047")
    assert there()


def test_the_rule_updates_go_up_down_and_up(empty_database):
    engine = empty_database
    _alembic(engine, "upgrade", "0048")
    assert inspect(engine).has_table("rule_updates")
    _alembic(engine, "downgrade", "0047")
    assert not inspect(engine).has_table("rule_updates")
    _alembic(engine, "upgrade", "0048")
    assert inspect(engine).has_table("rule_updates")


def test_the_bin_goes_up_down_and_up(empty_database):
    engine = empty_database
    tables = ("bin", "blocked_references", "notifications")

    def there():
        return [inspect(engine).has_table(name) for name in tables]

    def functions():
        query = text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'purge%'")
        with engine.connect() as connection:
            return connection.execute(query).scalar_one()

    _alembic(engine, "upgrade", "0049")
    assert (there(), functions()) == ([True] * 3, 5)
    _alembic(engine, "downgrade", "0048")
    assert (there(), functions()) == ([False] * 3, 0)
    _alembic(engine, "upgrade", "0049")
    assert (there(), functions()) == ([True] * 3, 5)


def test_the_procedure_migration_goes_up_down_and_up(empty_database):
    engine = empty_database
    functions = text(
        "SELECT proname, prosrc, proacl::text FROM pg_proc WHERE proname IN"
        " ('purge_reference', 'add_release_outbox_rows') ORDER BY proname"
    )

    def state():
        with engine.connect() as connection:
            areas = connection.execute(text("SELECT area, public FROM area_settings")).all()
            index = "SELECT count(*) FROM pg_indexes WHERE indexname = 'nodes_search_trgm_idx'"
            return (
                connection.execute(functions).all(),
                sorted(areas),
                connection.execute(text(index)).scalar_one(),
            )

    _alembic(engine, "upgrade", "0053")
    before = state()
    assert before[2] == 1
    _alembic(engine, "upgrade", "0054")
    after = state()
    assert after[0] != before[0] and ("ayurveda", True) in after[1] and after[2] == 1
    _alembic(engine, "downgrade", "0053")
    assert state() == before
    _alembic(engine, "upgrade", "0054")
    assert state() == after


def test_the_patterns_of_a_harmful_dose_go_up_down_and_up(empty_database):
    engine = empty_database

    def rules():
        with engine.connect() as connection:
            query = "SELECT version, count(*) FROM safety_rules GROUP BY version"
            return {version: count for version, count in connection.execute(text(query))}

    _alembic(engine, "upgrade", "0054")
    before = rules()
    _alembic(engine, "upgrade", "0055")
    after = rules()
    assert set(after) == {1, 2, 3, 4} and after[4] > 0
    assert {version: after[version] for version in before} == before
    with pytest.raises(DBAPIError, match="locked"), engine.begin() as connection:
        connection.execute(text("DELETE FROM safety_rules"))
    _alembic(engine, "downgrade", "0054")
    assert rules() == before
    _alembic(engine, "upgrade", "0055")
    assert rules() == after


def test_the_book_study_goes_up_down_and_up(empty_database):
    engine = empty_database
    tables = ("study_runs", "study_sections", "study_questions", "study_proposals", "study_links")

    def there():
        return [inspect(engine).has_table(name) for name in tables]

    _alembic(engine, "upgrade", "0056")
    assert there() == [True] * 5
    _alembic(engine, "downgrade", "0055")
    assert there() == [False] * 5
    _alembic(engine, "upgrade", "0056")
    assert there() == [True] * 5


def test_the_everyday_questions_go_up_down_and_up(empty_database):
    engine = empty_database

    def state():
        with engine.connect() as connection:
            weight = "SELECT value FROM adapt_params WHERE name = 'rank.question'"
            check = (
                "SELECT pg_get_constraintdef(oid) LIKE '%questions%' FROM pg_constraint"
                " WHERE conname = 'review_items_item_type_check'"
            )
            return (
                [inspect(engine).has_table(name) for name in ("question_sets", "rule_questions")],
                connection.execute(text(weight)).scalar_one_or_none(),
                connection.execute(text(check)).scalar_one(),
            )

    _alembic(engine, "upgrade", "0057")
    assert state() == ([True, True], 1.0, True)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (email, display_name, password_hash) VALUES ('a', 'A', 'x');"
                "INSERT INTO review_items"
                " (id, item_type, item_id, version, area, author_id, required_approvals, status)"
                " SELECT gen_random_uuid(), 'questions', gen_random_uuid(), 1, 'gita_yoga', id, 1,"
                " 'open' FROM users;"
                "INSERT INTO approvals (id, review_item_id, approver_id, role, decision)"
                " SELECT gen_random_uuid(), i.id, u.id, 'expert', 'approve'"
                " FROM review_items i, users u"
            )
        )
    # The downgrade also removes the reviews of the questions and their approvals.
    _alembic(engine, "downgrade", "0056")
    assert state() == ([False, False], None, False)
    _alembic(engine, "upgrade", "0057")
    assert state() == ([True, True], 1.0, True)


def test_the_authors_of_a_copy_and_of_a_comment_go_up_down_and_up(empty_database):
    engine = empty_database

    def there():
        found = inspect(engine)
        return [
            name in {column["name"] for column in found.get_columns(table)}
            for table, name in (
                ("nodes", "source_item_id"),
                ("study_sections", "contributor_ids"),
                ("study_questions", "writer_ids"),
            )
        ]

    _alembic(engine, "upgrade", "0057")
    assert there() == [False] * 3
    _alembic(engine, "upgrade", "0058")
    assert there() == [True] * 3
    _alembic(engine, "downgrade", "0057")
    assert there() == [False] * 3
    _alembic(engine, "upgrade", "0058")
    assert there() == [True] * 3
