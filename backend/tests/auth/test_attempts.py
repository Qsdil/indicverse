"""The failures make a delay that grows. The delay has an upper limit."""

import re

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.modules.audit.models import AuditEntry
from app.modules.auth import attempts
from app.modules.auth.models import UserSession
from app.modules.auth.totp import encrypt_secret
from tests.conftest import TEST_PASSWORD, make_user

BASE = "/api/v1/auth"


@pytest.fixture(autouse=True)
def no_client_limit(monkeypatch):
    """Remove the limit for each client. These tests examine the delay after failures."""
    monkeypatch.setattr("app.modules.auth.routes.check_rate", lambda *args, **kwargs: True)


def _login(client, email, password=TEST_PASSWORD):
    return client.post(f"{BASE}/login", json={"email": email, "password": password})


def _client_at(client, address):
    """Give a client of the same app with a different address."""
    return TestClient(client.app, client=(address, 1234))


def _end_delay(engine):
    with engine.begin() as connection:
        connection.execute(text("UPDATE login_attempts SET blocked_until = now()"))


def _totp_user(db):
    secret = pyotp.random_base32()
    user = make_user(db, "reviewer", "mathematics", totp=True)
    user.totp_secret_enc = encrypt_secret(secret)
    db.flush()
    return user, secret


def _verify(client, user, code):
    login = _login(client, user.email)
    assert login.status_code == 200, login.text
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    return client.post(f"{BASE}/totp/verify", json={"code": code}, headers=headers)


def test_the_delay_grows_and_has_an_upper_limit():
    delays = [attempts.delay_seconds(count) for count in range(1, 12)]
    assert delays == [0, 0, 0, 0, 30, 60, 120, 240, 480, 900, 900]
    assert attempts.delay_seconds(1_000_000) == 900


def test_five_wrong_passwords_start_the_delay(client, db):
    user = make_user(db, "reader")
    for _ in range(5):
        assert _login(client, user.email, "wrong").status_code == 401
    blocked = _login(client, user.email)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(blocked.headers["retry-after"]) <= 30
    assert "jg_session" not in blocked.cookies


def test_an_unknown_email_gives_the_same_answers(client, db):
    known = make_user(db, "reader").email
    answers = {
        email: [
            (response.status_code, response.json())
            for response in [_login(client, email, "wrong") for _ in range(7)]
        ]
        for email in (known, "nobody@example.org")
    }
    assert answers[known] == answers["nobody@example.org"]
    assert answers[known][-1][0] == 429


def test_a_request_in_the_delay_does_not_make_the_delay_longer(client, db, engine):
    user = make_user(db, "reader")
    for _ in range(5):
        _login(client, user.email, "wrong")
    query = text("SELECT failures, blocked_until FROM login_attempts")
    with engine.connect() as connection:
        before = connection.execute(query).one()
    for _ in range(20):
        assert _login(client, user.email, "wrong").status_code == 429
    with engine.connect() as connection:
        assert connection.execute(query).one() == before


def test_the_user_can_log_in_after_the_delay(client, db, engine):
    user = make_user(db, "reader")
    for _ in range(5):
        _login(client, user.email, "wrong")
    _end_delay(engine)
    assert _login(client, user.email).status_code == 200
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM login_attempts")).scalar_one() == 0


def test_one_user_does_not_block_a_different_user(client, db):
    first, second = make_user(db, "reader"), make_user(db, "reader")
    for _ in range(6):
        _login(client, first.email, "wrong")
    assert _login(client, second.email).status_code == 200


def test_the_failures_of_one_client_do_not_stop_a_different_client(client, db):
    user = make_user(db, "reader")
    attacker = _client_at(client, "203.0.113.1")
    owner = _client_at(client, "203.0.113.2")
    for _ in range(5):
        assert _login(attacker, user.email, "wrong").status_code == 401
    assert _login(attacker, user.email).status_code == 429
    assert _login(owner, user.email).status_code == 200
    # The correct login of the owner does not end the delay of the attacker.
    assert _login(attacker, user.email).status_code == 429


def test_the_delay_of_one_client_does_not_show_if_an_email_exists(client, db):
    known = make_user(db, "reader").email
    answers = {}
    for email in (known, "nobody@example.org"):
        first = _client_at(client, "203.0.113.1")
        second = _client_at(client, "203.0.113.2")
        responses = [_login(first, email, "wrong") for _ in range(6)]
        responses.append(_login(second, email, "wrong"))
        answers[email] = [(answer.status_code, answer.json()) for answer in responses]
    assert answers[known] == answers["nobody@example.org"]
    assert [status for status, _ in answers[known]] == [401] * 5 + [429, 401]


def test_the_addresses_of_one_ipv6_network_are_one_client(client, db):
    """One client can use each address of its /64 network."""
    user = make_user(db, "reader")
    for number in range(1, 6):
        attacker = _client_at(client, f"2001:db8:0:1::{number}")
        assert _login(attacker, user.email, "wrong").status_code == 401
    assert _login(_client_at(client, "2001:db8:0:1:ffff::9"), user.email).status_code == 429
    assert _login(_client_at(client, "2001:db8:0:2::1"), user.email).status_code == 200


def test_an_ipv4_address_in_ipv6_form_is_one_client(client, db):
    """An address ::ffff:a.b.c.d is the same client as the IPv4 address a.b.c.d.

    It does not join a network with other addresses, as the addresses of one IPv6 /64 network do.
    """
    user = make_user(db, "reader")
    for _ in range(5):
        _login(_client_at(client, "::ffff:203.0.113.1"), user.email, "wrong")
    assert _login(_client_at(client, "203.0.113.1"), user.email).status_code == 429
    assert _login(_client_at(client, "::ffff:203.0.113.2"), user.email).status_code == 200


def test_a_new_session_does_not_reset_the_wrong_codes(client, db, engine):
    user, secret = _totp_user(db)
    # One wrong code in each session: the count of one session never reaches its limit.
    for _ in range(5):
        assert _verify(client, user, "000000").status_code == 400
    answer = _verify(client, user, pyotp.TOTP(secret).now())
    assert answer.status_code == 429
    assert answer.json()["error"]["code"] == "rate_limited"
    _end_delay(engine)
    assert _verify(client, user, pyotp.TOTP(secret).now()).status_code == 200
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM login_attempts")).scalar_one() == 0


def test_old_failures_are_deleted(engine):
    attempts.start_attempt("old")
    with engine.begin() as connection:
        connection.execute(text("UPDATE login_attempts SET last_at = now() - interval '25 hours'"))
    attempts.start_attempt("new")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM login_attempts")).scalar_one() == 1


def test_the_table_holds_no_email(client, engine):
    _login(client, "nobody@example.org", "wrong")
    with engine.connect() as connection:
        key = connection.execute(text("SELECT key_hash FROM login_attempts")).scalar_one()
    assert len(key) == 64 and "nobody" not in key


def test_parallel_attempts_are_all_counted(engine):
    """The count is before the check of the password, so parallel requests get no more guesses."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as pool:
        waits = list(pool.map(lambda _: attempts.start_attempt("same"), range(20)))
    assert waits.count(0) == attempts.FREE_FAILURES


def test_a_code_works_one_time(client, db):
    user, secret = _totp_user(db)
    code = pyotp.TOTP(secret).now()
    assert _verify(client, user, code).status_code == 200
    again = _verify(client, user, code)
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_code"


def test_an_older_code_does_not_work_after_a_newer_code(client, db):
    import time

    user, secret = _totp_user(db)
    totp = pyotp.TOTP(secret)
    now = time.time()
    assert _verify(client, user, totp.at(now + 30)).status_code == 200
    assert _verify(client, user, totp.at(now)).status_code == 400


def test_the_code_of_the_set_up_does_not_work_again(client, db):
    from urllib.parse import parse_qs, urlparse

    user = make_user(db, "reviewer", "mathematics")
    headers = {"X-CSRF-Token": _login(client, user.email).json()["csrf_token"]}
    uri = client.post(f"{BASE}/totp/enroll", headers=headers).json()["otpauth_uri"]
    code = pyotp.TOTP(parse_qs(urlparse(uri).query)["secret"][0]).now()
    confirm = client.post(f"{BASE}/totp/confirm", json={"code": code}, headers=headers)
    assert confirm.status_code == 200
    assert _verify(client, user, code).status_code == 400


def test_an_unreadable_secret_gives_a_clear_error(client, db):
    user, _ = _totp_user(db)
    user.totp_secret_enc = "not-a-token"
    db.flush()
    answer = _verify(client, user, "123456")
    assert answer.status_code == 500
    assert answer.json()["error"]["code"] == "totp_unreadable"
    assert db.execute(select(UserSession.totp_failures)).scalar_one() == 0


def _delay_rows(db, action):
    query = select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)
    return [(row.target_id, row.reason) for row in db.execute(query).scalars()]


def _assert_delay_row(row, user, start, delay):
    """Examine one audit row. It gives the time that stays, so a slow check makes it smaller."""
    target_id, reason = row
    assert target_id == str(user.id)
    seconds = re.fullmatch(rf"{start} must wait (\d+) seconds\.", reason)
    assert seconds, reason
    assert 1 <= int(seconds[1]) <= delay


def _stored_delay(engine):
    """Give the full delay. One transaction writes the two times, so the result is exact."""
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT extract(epoch FROM blocked_until - last_at)::integer FROM login_attempts")
        ).scalar_one()


def test_the_start_of_a_login_delay_is_in_the_audit_log(client, db, engine):
    user = make_user(db, "reader")
    for _ in range(4):
        _login(client, user.email, "wrong")
    assert _delay_rows(db, "auth.login_delayed") == []
    # The requests in the delay add no more rows.
    for _ in range(3):
        _login(client, user.email, "wrong")
    [first] = _delay_rows(db, "auth.login_delayed")
    _assert_delay_row(first, user, "The next login", 30)
    assert _stored_delay(engine) == 30
    _end_delay(engine)
    _login(client, user.email, "wrong")
    again, second = _delay_rows(db, "auth.login_delayed")
    assert again == first
    _assert_delay_row(second, user, "The next login", 60)
    assert _stored_delay(engine) == 60


def test_a_correct_password_at_the_limit_gives_no_delay_row(client, db):
    user = make_user(db, "reader")
    for _ in range(4):
        _login(client, user.email, "wrong")
    assert _login(client, user.email).status_code == 200
    assert _delay_rows(db, "auth.login_delayed") == []


def test_the_start_of_a_code_delay_is_in_the_audit_log(client, db, engine):
    user, _ = _totp_user(db)
    for _ in range(6):
        _verify(client, user, "000000")
    [row] = _delay_rows(db, "auth.totp_delayed")
    _assert_delay_row(row, user, "The next code", 30)
    assert _stored_delay(engine) == 30
