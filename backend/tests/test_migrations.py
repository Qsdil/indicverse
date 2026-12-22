import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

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
