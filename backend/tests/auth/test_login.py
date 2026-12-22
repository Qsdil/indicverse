from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select

from app.config import get_settings
from app.modules.audit.models import AuditEntry
from app.modules.auth.models import UserRole, UserSession
from app.modules.auth.service import audit_role
from tests.conftest import TEST_PASSWORD, login_as, make_user


def _login(client, user, password=TEST_PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": user.email, "password": password})


def _actions(db):
    return set(db.execute(select(AuditEntry.action)).scalars())


def test_login_reader_done(client, db):
    user = make_user(db, "reader")
    response = _login(client, user)
    assert response.status_code == 200
    assert response.json()["next"] == "done"
    assert "jg_session" in response.cookies
    header = response.headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=strict" in header
    me = client.get("/api/v1/auth/me")
    assert me.json()["email"] == user.email
    assert "password_hash" not in me.text and "totp_secret" not in me.text
    assert "auth.login" in _actions(db)


def test_login_wrong_password(client, db):
    user = make_user(db, "reader")
    response = _login(client, user, "wrong-password")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"
    assert "jg_session" not in response.cookies
    assert "auth.login_failed" in _actions(db)


@pytest.mark.parametrize("email_exists", [True, False])
def test_a_failed_login_reads_the_user_one_time(client, db, email_exists):
    """m19: the audit entry of a failure uses the user of the password check."""
    user = make_user(db, "reader")
    statements = []

    def count(conn, cursor, statement, *rest):
        if "FROM users" in statement:
            statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", count)
    try:
        email = user.email if email_exists else "nobody@example.org"
        response = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})
    finally:
        event.remove(connection, "before_cursor_execute", count)
    assert response.status_code == 401
    assert len(statements) == 1


def test_login_unknown_email_and_inactive_user(client, db):
    response = client.post("/api/v1/auth/login", json={"email": "no@x.org", "password": "x"})
    assert response.status_code == 401
    user = make_user(db, "reader")
    user.is_active = False
    db.flush()
    assert _login(client, user).status_code == 401


def test_staff_login_needs_totp(client, db):
    assert _login(client, make_user(db, "reviewer", "mathematics")).json()["next"] == "totp_enroll"
    assert _login(client, make_user(db, "reviewer", "mathematics", True)).json()["next"] == "totp"


def test_csrf_required_on_post(client, db):
    login_as(client, make_user(db, "reader"))
    response = client.post("/api/v1/auth/logout")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf"


def test_a_wrong_csrf_token_is_refused(client, db):
    login_as(client, make_user(db, "reader"))
    response = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "wrong-token"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf"
    assert client.get("/api/v1/auth/me").status_code == 200


def test_logout_ends_session(client, db):
    headers = login_as(client, make_user(db, "reader"))
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401
    assert "auth.logout" in _actions(db)


def test_no_cookie_and_expired_session(client, db):
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"
    login_as(client, make_user(db, "reader"))
    for row in db.execute(select(UserSession)).scalars():
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_me_gives_csrf_token_and_totp_enabled(client, db):
    headers = login_as(client, make_user(db, "reader"))
    me = client.get("/api/v1/auth/me").json()
    assert me["csrf_token"] == headers["X-CSRF-Token"]
    assert me["totp_enabled"] is False


def test_me_reports_enabled_totp(client, db):
    _login(client, make_user(db, "reviewer", "mathematics", True))
    me = client.get("/api/v1/auth/me").json()
    assert me["totp_enabled"] is True
    assert me["totp_passed"] is False


def test_login_and_me_are_not_stored(client, db):
    login = _login(client, make_user(db, "reader"))
    assert login.headers["cache-control"] == "no-store"
    assert client.get("/api/v1/auth/me").headers["cache-control"] == "no-store"


def _session_count(db, user):
    query = select(func.count()).select_from(UserSession).where(UserSession.user_id == user.id)
    return db.execute(query).scalar_one()


def test_a_new_login_ends_the_session_of_the_browser(client, db):
    staff, reader = make_user(db, "reviewer", "mathematics", True), make_user(db, "reader")
    _login(client, staff)
    old = client.cookies["jg_session"]
    assert _login(client, reader).status_code == 200
    assert _session_count(db, staff) == 0
    assert client.get("/api/v1/auth/me", headers={"Cookie": f"jg_session={old}"}).status_code == 401


def test_a_complete_login_ends_the_other_sessions_of_the_user(client, db):
    user = make_user(db, "reader")
    _login(client, user)
    second = TestClient(client.app)
    assert _login(second, user).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401
    assert second.get("/api/v1/auth/me").status_code == 200


def test_a_login_without_the_code_does_not_end_the_session_of_the_user(client, db):
    """A person who has only the password cannot close the session of the user."""
    import pyotp

    from app.modules.auth.totp import encrypt_secret

    secret = pyotp.random_base32()
    user = make_user(db, "reviewer", "mathematics", True)
    user.totp_secret_enc = encrypt_secret(secret)
    login_as(client, user)
    second = TestClient(client.app)
    headers = {"X-CSRF-Token": _login(second, user).json()["csrf_token"]}
    assert client.get("/api/v1/auth/me").status_code == 200
    code = pyotp.TOTP(secret).now()
    verify = second.post("/api/v1/auth/totp/verify", json={"code": code}, headers=headers)
    assert verify.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_a_login_deletes_the_expired_sessions(client, db):
    old = make_user(db, "reader")
    login_as(client, old)
    for row in db.execute(select(UserSession)).scalars():
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    _login(TestClient(client.app), make_user(db, "reader"))
    assert _session_count(db, old) == 0


@pytest.fixture
def secure_cookie(monkeypatch, client):
    monkeypatch.setattr(get_settings(), "cookie_secure", True)
    client.base_url = "https://testserver"


def _assert_secure_delete(response):
    header = response.headers["set-cookie"].lower()
    assert header.startswith('jg_session=""') and "max-age=0" in header
    assert "httponly" in header and "samesite=strict" in header
    assert "; secure" in header


def test_the_login_cookie_has_the_secure_flag(client, db, secure_cookie):
    response = _login(client, make_user(db, "reader"))
    assert "; secure" in response.headers["set-cookie"].lower()


def test_logout_deletes_the_cookie_with_the_same_flags(client, db, secure_cookie):
    headers = login_as(client, make_user(db, "reader"))
    _assert_secure_delete(client.post("/api/v1/auth/logout", headers=headers))


def test_a_closed_session_deletes_the_cookie_with_the_same_flags(client, db, secure_cookie):
    headers = login_as(client, make_user(db, "reviewer", "mathematics"))
    client.post("/api/v1/auth/totp/enroll", headers=headers)
    answers = [
        client.post("/api/v1/auth/totp/confirm", json={"code": "000000"}, headers=headers)
        for _ in range(5)
    ]
    assert answers[-1].status_code == 401
    _assert_secure_delete(answers[-1])


def test_the_audit_shows_the_role_with_the_most_rights(client, db):
    user = make_user(db, "reader")
    for role, area in (("reviewer", "mathematics"), ("superadmin", None), ("expert", "jyotisha")):
        db.add(UserRole(user_id=user.id, role=role, area=area))
    db.flush()
    _login(client, user)
    query = select(AuditEntry.actor_role).where(AuditEntry.action == "auth.login")
    assert db.execute(query).scalars().all()[-1] == "superadmin"
    assert audit_role(["reader", "expert", "reviewer"]) == "expert"
    assert audit_role([]) is None
