import getpass
import io
import traceback

import pyotp
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app import cli
from app.config import get_settings
from app.db import get_counter_engine, get_engine
from app.modules.auth.deps import user_roles
from app.modules.auth.models import User
from tests.conftest import TEST_PASSWORD

EMAIL = "cli-user@example.org"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
CREATE_SUPERADMIN = ["create-superadmin", "--email", EMAIL, "--name", "Test user"]
CREATE_REVIEWER = [
    *["create-user", "--email", EMAIL, "--name", "Test user"],
    *["--role", "reviewer", "--area", "gita_yoga"],
]


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture(autouse=True)
def command(db, monkeypatch):
    """Run the commands in the transaction of the test, with a password on standard input."""
    monkeypatch.setattr(cli, "get_engine", db.connection)
    monkeypatch.setattr("sys.stdin", io.StringIO(TEST_PASSWORD + "\n"))
    monkeypatch.delenv("JG_ENV", raising=False)
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


def set_env(monkeypatch, value):
    monkeypatch.setenv("JG_ENV", value)
    get_settings.cache_clear()


def find_user(db):
    return db.execute(select(User).where(User.email == EMAIL)).scalar_one_or_none()


def log_in(client):
    return client.post("/api/v1/auth/login", json={"email": EMAIL, "password": TEST_PASSWORD})


@pytest.mark.parametrize(
    "argv, roles",
    [
        (CREATE_SUPERADMIN, [("superadmin", None)]),
        (CREATE_REVIEWER, [("reviewer", "gita_yoga")]),
    ],
)
def test_the_password_comes_from_standard_input(db, client, argv, roles):
    assert cli.main(argv) == 0
    assert [tuple(row) for row in user_roles(db, find_user(db))] == roles
    response = log_in(client)
    assert response.status_code == 200
    assert response.json()["next"] == "totp_enroll"


def test_a_terminal_asks_for_the_password_two_times(db, client, monkeypatch):
    answers = [TEST_PASSWORD, TEST_PASSWORD]
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr(getpass, "getpass", lambda prompt: answers.pop())
    assert cli.main(CREATE_REVIEWER) == 0
    assert answers == []
    assert log_in(client).status_code == 200


def test_two_different_passwords_make_no_user(db, monkeypatch, capsys):
    answers = [TEST_PASSWORD, TEST_PASSWORD + "x"]
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr(getpass, "getpass", lambda prompt: answers.pop())
    assert cli.main(CREATE_REVIEWER) == 1
    assert "do not match" in capsys.readouterr().err
    assert find_user(db) is None


@pytest.mark.parametrize("text", ["", "short\n"])
def test_a_short_password_makes_no_user(db, monkeypatch, capsys, text):
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert cli.main(CREATE_REVIEWER) == 1
    assert "12 or more characters" in capsys.readouterr().err
    assert find_user(db) is None


def test_create_user_refuses_a_role_without_its_area(db, capsys):
    argv = ["create-user", "--email", EMAIL, "--name", "Test user", "--role", "reviewer"]
    assert cli.main(argv) == 1
    assert "needs an area" in capsys.readouterr().err
    assert find_user(db) is None


@pytest.mark.parametrize("argv", [CREATE_SUPERADMIN, CREATE_REVIEWER])
def test_totp_secret_works_in_the_test_environment(db, client, monkeypatch, argv):
    set_env(monkeypatch, "test")
    assert cli.main([*argv, "--totp-secret", SECRET]) == 0
    response = log_in(client)
    assert response.json()["next"] == "totp"
    code = pyotp.TOTP(SECRET).now()
    headers = {"X-CSRF-Token": response.json()["csrf_token"]}
    answer = client.post("/api/v1/auth/totp/verify", json={"code": code}, headers=headers)
    assert answer.status_code == 200


@pytest.mark.parametrize("env", [None, "", "production", "TEST"])
@pytest.mark.parametrize("argv", [CREATE_SUPERADMIN, CREATE_REVIEWER])
def test_totp_secret_is_refused_in_each_other_environment(db, monkeypatch, capsys, argv, env):
    if env is not None:
        set_env(monkeypatch, env)
    assert cli.main([*argv, "--totp-secret", SECRET]) == 1
    assert "JG_ENV=test" in capsys.readouterr().err
    assert find_user(db) is None


@pytest.mark.parametrize("argv", [CREATE_SUPERADMIN, CREATE_REVIEWER])
def test_a_duplicate_email_gives_a_short_message(db, monkeypatch, capsys, argv):
    assert cli.main(argv) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(TEST_PASSWORD + "\n"))
    capsys.readouterr()
    assert cli.main(argv) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == f"A user with the email {EMAIL} exists.\n"


def test_a_database_error_does_not_show_the_values():
    with pytest.raises(DBAPIError) as error:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT CAST(:value AS integer)"), {"value": "argon2-hash"})
    assert "[SQL parameters hidden" in str(error.value)


def test_a_different_database_error_does_not_give_the_duplicate_message(db, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise IntegrityError("INSERT", {}, Exception("a different constraint"))

    monkeypatch.setattr(cli, "create_user", broken)
    with pytest.raises(IntegrityError):
        cli.main(CREATE_REVIEWER)
    assert "exists" not in capsys.readouterr().err


@pytest.mark.parametrize("get", [get_engine, get_counter_engine])
def test_a_database_error_does_not_show_the_detail(engine, get):
    """The detail line of Postgres can have a full row, for example a password hash."""
    insert = text(
        "INSERT INTO users (email, display_name, password_hash) VALUES ('a@b', NULL, 'argon2-hash')"
    )
    with pytest.raises(IntegrityError) as error:
        with get().connect() as connection:
            connection.execute(insert)
    shown = "".join(traceback.format_exception(error.value))
    assert 'null value in column "display_name"' in shown
    assert "Failing row" not in shown
    assert "argon2-hash" not in str(error.value.orig)
