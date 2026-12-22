from tests.conftest import login_as, make_user


def test_require_roles_blocks_without_totp(client, db):
    user = make_user(db, "superadmin")
    client.post("/api/v1/auth/login", json={"email": user.email, "password": "test-password-12345"})
    response = client.get("/api/v1/audit")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "totp_required"


def test_superadmin_with_totp_reads_audit(client, db):
    login_as(client, make_user(db, "superadmin", totp=True))
    assert client.get("/api/v1/audit").status_code == 200


def test_reader_cannot_read_audit(client, db):
    login_as(client, make_user(db, "reader"))
    response = client.get("/api/v1/audit")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_anonymous_cannot_read_audit(client):
    response = client.get("/api/v1/audit")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"
