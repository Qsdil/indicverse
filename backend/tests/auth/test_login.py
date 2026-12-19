from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.modules.audit.models import AuditEntry
from app.modules.auth.models import UserSession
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
