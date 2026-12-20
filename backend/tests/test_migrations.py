import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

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
