import uuid
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest
from sqlalchemy import select

from app.modules.audit.models import AuditEntry
from app.modules.auth.models import User, UserSession
from app.modules.auth.totp import decrypt_secret, encrypt_secret, matching_step
from tests.conftest import TEST_PASSWORD, login_as, make_user

BASE = "/api/v1/auth"


def _login(client, user) -> dict[str, str]:
    """Log in without the TOTP shortcut of login_as."""
    response = client.post(f"{BASE}/login", json={"email": user.email, "password": TEST_PASSWORD})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _enroll(client, headers) -> str:
    response = client.post(f"{BASE}/totp/enroll", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "<svg" in body["qr_svg"]
    uri = urlparse(body["otpauth_uri"])
    assert "Jnana" in body["otpauth_uri"]
    return parse_qs(uri.query)["secret"][0]


def _actions(db):
    return set(db.execute(select(AuditEntry.action)).scalars())


def test_enroll_then_confirm(client, db):
    user = make_user(db, "reviewer", "mathematics")
    headers = _login(client, user)
    secret = _enroll(client, headers)
    ok = client.post(
        f"{BASE}/totp/confirm", json={"code": pyotp.TOTP(secret).now()}, headers=headers
    )
    assert ok.status_code == 200
    db.refresh(user)
    assert user.totp_enabled is True
    assert client.get(f"{BASE}/me").json()["totp_passed"] is True
    again = client.post(f"{BASE}/totp/enroll", headers=headers)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_enrolled"
    assert {"auth.totp_enrolled", "auth.totp_passed"} <= _actions(db)


def test_enroll_response_is_not_stored(client, db):
    headers = _login(client, make_user(db, "reviewer", "mathematics"))
    response = client.post(f"{BASE}/totp/enroll", headers=headers)
    assert response.headers["cache-control"] == "no-store"


def test_confirm_wrong_code(client, db):
    headers = _login(client, make_user(db, "reviewer", "mathematics"))
    _enroll(client, headers)
    response = client.post(f"{BASE}/totp/confirm", json={"code": "000000"}, headers=headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_code"


def test_verify_wrong_code(client, db):
    user = make_user(db, "reviewer", "mathematics", totp=True)
    user.totp_secret_enc = encrypt_secret(pyotp.random_base32())
    db.flush()
    headers = _login(client, user)
    response = client.post(f"{BASE}/totp/verify", json={"code": "000000"}, headers=headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_code"
    assert db.execute(select(UserSession.totp_failures)).scalar_one() == 1


def test_verify_right_code(client, db):
    secret = pyotp.random_base32()
    user = make_user(db, "reviewer", "mathematics", totp=True)
    user.totp_secret_enc = encrypt_secret(secret)
    db.flush()
    headers = _login(client, user)
    response = client.post(
        f"{BASE}/totp/verify", json={"code": pyotp.TOTP(secret).now()}, headers=headers
    )
    assert response.status_code == 200
    assert client.get(f"{BASE}/me").json()["totp_passed"] is True
    assert "auth.totp_passed" in _actions(db)


def test_verify_needs_enrolment(client, db):
    headers = _login(client, make_user(db, "reviewer", "mathematics"))
    response = client.post(f"{BASE}/totp/verify", json={"code": "123456"}, headers=headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_enrolled"


def test_code_must_be_six_digits(client, db):
    headers = _login(client, make_user(db, "reviewer", "mathematics", totp=True))
    response = client.post(f"{BASE}/totp/verify", json={"code": "12ab56"}, headers=headers)
    assert response.status_code == 422


def test_confirm_before_enroll_gives_409(client, db):
    headers = _login(client, make_user(db, "reviewer", "mathematics"))
    response = client.post(f"{BASE}/totp/confirm", json={"code": "123456"}, headers=headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_enrolled"


def test_five_wrong_codes_close_session_on_verify(client, db):
    user = make_user(db, "reviewer", "mathematics", totp=True)
    user.totp_secret_enc = encrypt_secret(pyotp.random_base32())
    db.flush()
    headers = _login(client, user)
    answers = [
        client.post(f"{BASE}/totp/verify", json={"code": "000000"}, headers=headers)
        for _ in range(5)
    ]
    assert [answer.status_code for answer in answers] == [400, 400, 400, 400, 401]
    assert answers[-1].json()["error"]["code"] == "session_closed"
    assert client.get(f"{BASE}/me").status_code == 401


def test_a_right_code_sets_the_failure_count_to_0(client, db):
    secret = pyotp.random_base32()
    user = make_user(db, "reviewer", "mathematics", totp=True)
    user.totp_secret_enc = encrypt_secret(secret)
    db.flush()
    headers = _login(client, user)
    for _ in range(2):
        client.post(f"{BASE}/totp/verify", json={"code": "000000"}, headers=headers)
    assert db.execute(select(UserSession.totp_failures)).scalar_one() == 2
    right = {"code": pyotp.TOTP(secret).now()}
    assert client.post(f"{BASE}/totp/verify", json=right, headers=headers).status_code == 200
    assert db.execute(select(UserSession.totp_failures)).scalar_one() == 0


def test_five_wrong_codes_close_session(client, db):
    headers = _login(client, make_user(db, "reviewer", "mathematics"))
    _enroll(client, headers)
    for _ in range(4):
        r = client.post(f"{BASE}/totp/confirm", json={"code": "000000"}, headers=headers)
        assert r.status_code == 400
    last = client.post(f"{BASE}/totp/confirm", json={"code": "000000"}, headers=headers)
    assert last.status_code == 401
    assert last.json()["error"]["code"] == "session_closed"
    assert client.get(f"{BASE}/me").status_code == 401
    assert "auth.totp_failed" in _actions(db)


def test_secret_is_encrypted_in_db(client, db):
    user = make_user(db, "reviewer", "mathematics")
    headers = _login(client, user)
    secret = _enroll(client, headers)
    stored = db.execute(select(User.totp_secret_enc).where(User.id == user.id)).scalar_one()
    assert stored and stored != secret and secret not in stored
    assert decrypt_secret(stored) == secret


def test_unknown_email_audit_target_is_hashed(client, db):
    import hashlib

    client.post(f"{BASE}/login", json={"email": "  Nobody@X.org ", "password": "x"})
    entry = db.execute(
        select(AuditEntry).where(AuditEntry.action == "auth.login_failed")
    ).scalar_one()
    assert entry.target_id == hashlib.sha256(b"nobody@x.org").hexdigest()
    assert "nobody" not in entry.target_id


def test_login_field_lengths(client):
    long_email = client.post(f"{BASE}/login", json={"email": "a" * 321, "password": "x"})
    long_pass = client.post(f"{BASE}/login", json={"email": "a@x.org", "password": "p" * 1025})
    assert long_email.status_code == 422
    assert long_pass.status_code == 422


def test_email_is_lower_case(client, db):
    from app.modules.auth.service import create_user

    user = create_user(
        db,
        email="  Mixed.Case@Example.ORG ",
        display_name="M",
        password=TEST_PASSWORD,
        role="reader",
    )
    assert user.email == "mixed.case@example.org"
    response = client.post(
        f"{BASE}/login", json={"email": "MIXED.case@example.org ", "password": TEST_PASSWORD}
    )
    assert response.status_code == 200


def test_failure_count_survives_overlapping_transactions(engine):
    """Two connections load the same row, then both add one failure. The count must be 2."""
    from sqlalchemy.orm import Session

    from app.modules.auth.models import UserRole
    from app.modules.auth.passwords import hash_password
    from app.modules.auth.sessions import add_totp_failure, create_session

    with Session(engine) as setup:
        user = User(
            email=f"overlap-{uuid.uuid4().hex}@example.org",
            display_name="Overlap",
            password_hash=hash_password(TEST_PASSWORD),
        )
        setup.add(user)
        setup.flush()
        setup.add(UserRole(user_id=user.id, role="reviewer", area="mathematics"))
        _, row = create_session(setup, user)
        user_id, row_id = user.id, row.id
        setup.commit()
    try:
        with Session(engine) as first, Session(engine) as second:
            first_row = first.get(UserSession, row_id)
            second_row = second.get(UserSession, row_id)
            assert add_totp_failure(first, first_row) == 1
            first.commit()
            assert add_totp_failure(second, second_row) == 2
            second.commit()
        with Session(engine) as check:
            assert check.get(UserSession, row_id).totp_failures == 2
    finally:
        with Session(engine) as cleanup:
            cleanup.delete(cleanup.get(User, user_id))
            cleanup.commit()


@pytest.mark.parametrize("code", ["१२३४५६", "１２３４５６", "12345٦", "123456\n"])
def test_a_code_has_only_the_digits_0_to_9(client, db, code):
    user = make_user(db, "reviewer", "mathematics", totp=True)
    user.totp_secret_enc = encrypt_secret(pyotp.random_base32())
    headers = login_as(client, user)
    answer = client.post("/api/v1/auth/totp/verify", json={"code": code}, headers=headers)
    assert answer.status_code == 422


@pytest.mark.parametrize("code", ["१२३४५६", "12345é", ""])
def test_matching_step_refuses_other_characters(code):
    assert matching_step(pyotp.random_base32(), code) is None
