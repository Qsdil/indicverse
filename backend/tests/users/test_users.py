import hashlib
import importlib

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db import get_session
from app.errors import AppError, register_error_handlers
from app.modules.audit.models import AuditEntry
from app.modules.auth.models import User, UserRole, UserSession
from app.modules.auth.service import create_user
from app.modules.users.models import ApiKey
from app.modules.users.service import api_key_client
from tests.conftest import login_as, make_user

NEW_USER = {
    "email": "New.Person@Example.org",
    "display_name": "New Person",
    "password": "a-long-password-123",
    "roles": [
        {"role": "reviewer", "area": "gita_yoga"},
        {"role": "expert", "area": "gita_yoga"},
    ],
}


def _admin(db, client):
    admin = make_user(db, "superadmin", totp=True)
    return admin, login_as(client, admin)


def _roles(db, user_id):
    rows = db.execute(select(UserRole.role, UserRole.area).where(UserRole.user_id == user_id)).all()
    return sorted((r, a) for r, a in rows)


def _actions(db):
    return [a for (a,) in db.execute(select(AuditEntry.action).order_by(AuditEntry.id))]


def test_superadmin_creates_user_with_two_roles(db, client):
    _, headers = _admin(db, client)
    response = client.post(
        "/api/v1/users", json={**NEW_USER, "reason": "new team"}, headers=headers
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "new.person@example.org"
    assert sorted((r["role"], r["area"]) for r in body["roles"]) == [
        ("expert", "gita_yoga"),
        ("reviewer", "gita_yoga"),
    ]
    assert "password" not in response.text and "hash" not in response.text
    entry = (
        db.execute(select(AuditEntry).where(AuditEntry.action == "user.create")).scalars().all()[-1]
    )
    assert entry.reason == "new team"
    assert entry.actor_role == "superadmin"
    assert entry.target_id == body["id"]


def test_the_create_and_the_roles_change_entries_have_one_shape(db, client, monkeypatch):
    """The two entries write the roles in the same way (m27)."""
    from app.modules.audit import service as audit

    written = {}

    def spy(session, **values):
        written[values["action"]] = values
        return audit.record(session, **values)

    monkeypatch.setattr("app.modules.auth.service.record", spy)
    monkeypatch.setattr("app.modules.users.service.record", spy)
    _, headers = _admin(db, client)
    created = client.post("/api/v1/users", json=NEW_USER, headers=headers).json()
    roles = [{"role": "reader", "area": None}]
    client.put(f"/api/v1/users/{created['id']}/roles", json={"roles": roles}, headers=headers)
    assert written["user.create"]["after"] == {
        "email": "new.person@example.org",
        "roles": [
            {"role": "expert", "area": "gita_yoga"},
            {"role": "reviewer", "area": "gita_yoga"},
        ],
    }
    assert written["user.roles_change"]["after"] == {"roles": roles}


UNKNOWN = "00000000-0000-0000-0000-000000000000"
SUPERADMIN_ROUTES = [
    ("GET", "/api/v1/users", None),
    ("POST", "/api/v1/users", NEW_USER),
    ("PUT", f"/api/v1/users/{UNKNOWN}/roles", {"roles": [{"role": "reader", "area": None}]}),
    ("POST", f"/api/v1/users/{UNKNOWN}/deactivate", {}),
    ("POST", f"/api/v1/users/{UNKNOWN}/activate", {}),
    ("GET", "/api/v1/api-keys", None),
    ("POST", "/api/v1/api-keys", {"name": "key"}),
    ("POST", f"/api/v1/api-keys/{UNKNOWN}/revoke", {}),
]
# The audit log also lets the developer read it, so its test is in tests/auth/test_roles.py.


@pytest.mark.parametrize(("method", "url", "body"), SUPERADMIN_ROUTES)
@pytest.mark.parametrize("role", ["developer", "reviewer", "reader"])
def test_each_route_of_the_superadmin_refuses_the_other_roles(db, client, method, url, body, role):
    """m26: a different staff role, with its TOTP check done, gets 403 on each of these routes."""
    area = None if role == "reader" else "gita_yoga"
    headers = login_as(client, make_user(db, role, area=area, totp=True))
    response = client.request(method, url, json=body, headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (403, "forbidden")


def test_non_superadmin_cannot_create_user(db, client):
    user = make_user(db, "developer", area="gita_yoga", totp=True)
    headers = login_as(client, user)
    response = client.post("/api/v1/users", json=NEW_USER, headers=headers)
    assert response.status_code == 403


@pytest.mark.parametrize(
    "roles",
    [
        [{"role": "reviewer", "area": None}],
        [{"role": "superadmin", "area": "gita_yoga"}],
        [{"role": "wizard", "area": None}],
        [{"role": "reviewer", "area": "cooking"}],
        [],
    ],
)
def test_invalid_roles_rejected(db, client, roles):
    _, headers = _admin(db, client)
    response = client.post("/api/v1/users", json={**NEW_USER, "roles": roles}, headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_role"


def test_short_password_rejected(db, client):
    _, headers = _admin(db, client)
    response = client.post("/api/v1/users", json={**NEW_USER, "password": "short"}, headers=headers)
    assert response.status_code == 422


def test_duplicate_email_rejected(db, client):
    _, headers = _admin(db, client)
    assert client.post("/api/v1/users", json=NEW_USER, headers=headers).status_code == 201
    again = client.post("/api/v1/users", json=NEW_USER, headers=headers)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "email_exists"


def test_list_users_hides_secrets(db, client):
    _, headers = _admin(db, client)
    response = client.get("/api/v1/users", headers=headers)
    assert response.status_code == 200
    item = response.json()[0]
    assert set(item) == {"id", "email", "display_name", "is_active", "roles"}


def test_replace_roles(db, client):
    _, headers = _admin(db, client)
    created = client.post("/api/v1/users", json=NEW_USER, headers=headers).json()
    response = client.put(
        f"/api/v1/users/{created['id']}/roles",
        json={"roles": [{"role": "reader", "area": None}], "reason": "left team"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert _roles(db, created["id"]) == [("reader", None)]
    assert "user.roles_change" in _actions(db)


def test_superadmin_cannot_remove_own_superadmin_role(db, client):
    admin, headers = _admin(db, client)
    response = client.put(
        f"/api/v1/users/{admin.id}/roles",
        json={"roles": [{"role": "reader", "area": None}]},
        headers=headers,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "self_change"


def test_deactivate_deletes_sessions(db, client):
    _, headers = _admin(db, client)
    target = make_user(db, "reader")
    other = TestClient(client.app)
    login_as(other, target)
    assert db.query(UserSession).filter(UserSession.user_id == target.id).count() == 1
    response = client.post(
        f"/api/v1/users/{target.id}/deactivate", json={"reason": "left"}, headers=headers
    )
    assert response.status_code == 200, response.text
    db.refresh(target)
    assert target.is_active is False
    assert db.query(UserSession).filter(UserSession.user_id == target.id).count() == 0
    assert "user.deactivate" in _actions(db)


def test_superadmin_cannot_deactivate_self(db, client):
    admin, headers = _admin(db, client)
    response = client.post(f"/api/v1/users/{admin.id}/deactivate", json={}, headers=headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "self_change"


def _make_key(client, headers, name="partner"):
    response = client.post(
        "/api/v1/api-keys", json={"name": name, "reason": "partner"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_api_key_shown_once_and_hashed(db, client):
    _, headers = _admin(db, client)
    body = _make_key(client, headers)
    key = body["key"]
    prefix, secret = key.split("_")[1], key.split("_", 2)[2]
    assert key.startswith("jg_") and len(prefix) == 8
    row = db.execute(select(ApiKey)).scalars().one()
    assert row.prefix == prefix
    assert row.key_hash == hashlib.sha256(key.encode()).hexdigest()
    dump = db.execute(text("SELECT row_to_json(a)::text FROM api_keys a")).scalar_one()
    assert secret not in dump
    listed = client.get("/api/v1/api-keys", headers=headers)
    assert set(listed.json()[0]) == {"id", "name", "prefix", "created_at", "revoked_at"}
    assert secret not in listed.text
    audit_text = " ".join(
        str(v) for e in db.execute(select(AuditEntry)).scalars() for v in (e.reason, e.target_id)
    )
    assert secret not in audit_text
    assert "api_key.create" in _actions(db)


def _key_app(db):
    app = FastAPI()
    register_error_handlers(app)
    app.dependency_overrides[get_session] = lambda: db

    @app.get("/who")
    def who(row: ApiKey = Depends(api_key_client)):
        return {"name": row.name}

    return TestClient(app)


def test_valid_key_accepted(db, client):
    _, headers = _admin(db, client)
    key = _make_key(client, headers)["key"]
    assert _key_app(db).get("/who", headers={"X-API-Key": key}).json() == {"name": "partner"}


def test_revoked_key_rejected(db, client):
    _, headers = _admin(db, client)
    body = _make_key(client, headers)
    revoke = client.post(
        f"/api/v1/api-keys/{body['id']}/revoke", json={"reason": "leak"}, headers=headers
    )
    assert revoke.status_code == 200, revoke.text
    response = _key_app(db).get("/who", headers={"X-API-Key": body["key"]})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"
    assert "api_key.revoke" in _actions(db)


@pytest.mark.parametrize("value", [None, "garbage", "jg_abcdefgh_wrong", "jg_zzzzzzzz_x"])
def test_bad_key_rejected(db, value):
    headers = {} if value is None else {"X-API-Key": value}
    response = _key_app(db).get("/who", headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


def test_wrong_secret_with_real_prefix_rejected(db, client):
    _, headers = _admin(db, client)
    key = _make_key(client, headers)["key"]
    bad = key[:-3] + ("aaa" if not key.endswith("aaa") else "bbb")
    assert _key_app(db).get("/who", headers={"X-API-Key": bad}).status_code == 401


def test_the_audit_functions_get_no_secret(db, client, monkeypatch):
    """The audit log keeps a hash of "before" and "after". So examine the values before the hash."""
    calls = []
    for module in ("app.modules.users.service", "app.modules.auth.service"):
        real = importlib.import_module(module).record

        def spy(session, *, real=real, **fields):
            calls.append(fields)
            return real(session, **fields)

        monkeypatch.setattr(f"{module}.record", spy)
    _, headers = _admin(db, client)
    created = client.post("/api/v1/users", json=NEW_USER, headers=headers).json()
    roles = {"roles": [{"role": "reader", "area": None}]}
    client.put(f"/api/v1/users/{created['id']}/roles", json=roles, headers=headers)
    client.post(f"/api/v1/users/{created['id']}/deactivate", json={}, headers=headers)
    body = _make_key(client, headers)
    client.post(f"/api/v1/api-keys/{body['id']}/revoke", json={}, headers=headers)
    assert [call["action"] for call in calls] == [
        "user.create",
        "user.roles_change",
        "user.deactivate",
        "api_key.create",
        "api_key.revoke",
    ]
    recorded = repr(calls)
    secret = body["key"].split("_", 2)[2]
    stored = [db.execute(select(ApiKey.key_hash)).scalar_one()]
    stored += db.execute(select(User.password_hash)).scalars()
    for value in (NEW_USER["password"], secret, *stored):
        assert value not in recorded


def _entries(db, action):
    query = select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)
    return db.execute(query).scalars().all()


def test_deactivate_again_changes_nothing(db, client):
    _, headers = _admin(db, client)
    target = make_user(db, "reader")
    for _ in range(2):
        response = client.post(f"/api/v1/users/{target.id}/deactivate", json={}, headers=headers)
        assert (response.status_code, response.json()["is_active"]) == (200, False)
    assert len(_entries(db, "user.deactivate")) == 1


def test_activate_a_user_again(db, client):
    admin, headers = _admin(db, client)
    target = make_user(db, "reader")
    url = f"/api/v1/users/{target.id}"
    client.post(f"{url}/deactivate", json={}, headers=headers)
    for _ in range(2):
        response = client.post(f"{url}/activate", json={"reason": "came back"}, headers=headers)
        assert (response.status_code, response.json()["is_active"]) == (200, True)
    (entry,) = _entries(db, "user.activate")
    assert (entry.actor_id, entry.actor_role) == (admin.id, "superadmin")
    assert (entry.target_id, entry.reason) == (str(target.id), "came back")
    assert entry.before_hash != entry.after_hash
    login_as(TestClient(client.app), target)


def test_only_a_superadmin_can_activate(db, client):
    _, headers = _admin(db, client)
    missing = client.post(
        "/api/v1/users/00000000-0000-0000-0000-000000000000/activate", headers=headers
    )
    assert missing.status_code == 404
    target = make_user(db, "reader")
    client.cookies.clear()
    headers = login_as(client, make_user(db, "developer", totp=True))
    response = client.post(f"/api/v1/users/{target.id}/activate", headers=headers)
    assert response.status_code == 403


def test_the_database_finds_a_duplicate_email(db):
    """Two parallel requests can pass the first check. The second insert then fails."""
    values = {"display_name": "A", "password": "a-long-password-123", "role": "reader"}
    create_user(db, email="same@example.org", **values)
    with pytest.raises(AppError) as error:
        create_user(db, email="SAME@example.org", **values)
    assert (error.value.status, error.value.code) == (409, "email_exists")
    create_user(db, email="other@example.org", **values)


def test_a_different_integrity_error_is_not_a_duplicate_email(db):
    """A reader role two times breaks a different constraint."""
    with pytest.raises(IntegrityError):
        create_user(
            db,
            email="roles@example.org",
            display_name="A",
            password="a-long-password-123",
            role="reader",
            more_roles=[("reader", None)],
        )


def test_an_api_key_prefix_that_exists_gives_a_new_prefix(db, client, monkeypatch):
    _, headers = _admin(db, client)
    prefixes = iter("a" * 16 + "b" * 8)
    monkeypatch.setattr("app.modules.users.service.secrets.choice", lambda _: next(prefixes))
    first, second = _make_key(client, headers, "one"), _make_key(client, headers, "two")
    assert first["key"].startswith("jg_aaaaaaaa_")
    assert second["key"].startswith("jg_bbbbbbbb_")
