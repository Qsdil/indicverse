from tests.conftest import login_as, make_user


def test_require_roles_blocks_without_totp(client, db):
    user = make_user(db, "superadmin")
    client.post("/api/v1/auth/login", json={"email": user.email, "password": "test-password-12345"})
    assert client.get("/api/v1/audit").status_code == 403


def test_superadmin_with_totp_reads_audit(client, db):
    login_as(client, make_user(db, "superadmin", totp=True))
    assert client.get("/api/v1/audit").status_code == 200


def test_reader_cannot_read_audit(client, db):
    login_as(client, make_user(db, "reader"))
    assert client.get("/api/v1/audit").status_code == 403


def test_anonymous_cannot_read_audit(client):
    assert client.get("/api/v1/audit").status_code == 401
