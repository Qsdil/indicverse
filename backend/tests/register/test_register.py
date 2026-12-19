import hashlib

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.modules.audit.models import AuditEntry
from app.modules.register import service
from tests.conftest import login_as, make_user

PDF = b"%PDF-1.4\nbody of the test file\n"
SOURCE = {
    "code": "BG",
    "title_en": "Bhagavad Gita",
    "tradition_tags": ["itihasa"],
    "period": "ancient",
    "area": "gita_yoga",
}


@pytest.fixture
def storage(tmp_path, client):
    settings = get_settings().model_copy(update={"storage_dir": str(tmp_path)})
    client.app.dependency_overrides[get_settings] = lambda: settings
    return tmp_path


def _dev(db, client):
    return login_as(client, make_user(db, "developer", totp=True))


def _edition(client, headers, code="BG-GP"):
    source = client.post("/api/v1/sources", json=SOURCE, headers=headers)
    assert source.status_code == 201, source.text
    response = client.post(
        "/api/v1/editions",
        json={"source_id": source.json()["id"], "code": code, "title": "Gita Press"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, headers, edition_id, data=PDF, name="a.pdf", mime="application/pdf"):
    return client.post(
        f"/api/v1/editions/{edition_id}/files",
        files={"file": (name, data, mime)},
        headers=headers,
    )


def test_create_source_and_edition(db, client):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    assert edition["code"] == "BG-GP"
    sources = client.get("/api/v1/sources").json()
    assert [s["code"] for s in sources] == ["BG"]
    assert sources[0]["title_dev"] == "Not stated"
    assert [e["code"] for e in client.get("/api/v1/editions").json()] == ["BG-GP"]
    actions = [a for (a,) in db.execute(select(AuditEntry.action).order_by(AuditEntry.id))]
    assert "register.source_create" in actions
    assert "register.edition_create" in actions


def test_missing_editor_is_not_stated(db, client):
    edition = _edition(client, _dev(db, client))
    assert edition["editor"] == "Not stated"
    assert edition["publisher"] == "Not stated"
    assert edition["licence_note"] == "Not stated"
    assert edition["year"] is None
    assert edition["rights_status"] == "unknown"


def test_bad_values_give_422(db, client):
    headers = _dev(db, client)
    for change in ({"period": "future"}, {"tradition_tags": ["bad"]}, {"area": "cooking"}):
        response = client.post("/api/v1/sources", json={**SOURCE, **change}, headers=headers)
        assert response.status_code == 422
    source = client.post("/api/v1/sources", json=SOURCE, headers=headers).json()
    response = client.post(
        "/api/v1/editions",
        json={"source_id": source["id"], "code": "X", "title": "T", "rights_status": "bad"},
        headers=headers,
    )
    assert response.status_code == 422


def test_upload_stores_hash(db, client, storage):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    response = _upload(client, headers, edition["id"], name="../../evil.pdf")
    assert response.status_code == 201, response.text
    digest = hashlib.sha256(PDF).hexdigest()
    body = response.json()
    assert body["sha256"] == digest
    assert body["size"] == len(PDF)
    assert body["file_name"] == "evil.pdf"
    stored = storage / digest[:2] / digest
    assert stored.read_bytes() == PDF
    assert [p.name for p in storage.iterdir()] == [digest[:2]]
    assert any(
        a == "register.file_upload"
        for (a,) in db.execute(select(AuditEntry.action).order_by(AuditEntry.id))
    )


def test_duplicate_upload_rejected(db, client, storage):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    first = _upload(client, headers, edition["id"]).json()
    response = _upload(client, headers, edition["id"], name="b.pdf")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "duplicate_file"
    assert response.json()["existing_file_id"] == first["id"]
    assert list(storage.rglob("*.tmp")) == []


def test_upload_wrong_type_rejected(db, client, storage):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    response = _upload(client, headers, edition["id"], b"MZ", "a.exe", "application/x-msdownload")
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_type"


def test_upload_magic_mismatch_rejected(db, client, storage):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    response = _upload(client, headers, edition["id"], b"not a pdf at all")
    assert response.status_code == 415
    assert list(storage.rglob("*")) == []


def test_upload_too_large_rejected(db, client, storage, monkeypatch):
    monkeypatch.setattr(service, "MAX_FILE_BYTES", 10)
    headers = _dev(db, client)
    edition = _edition(client, headers)
    response = _upload(client, headers, edition["id"])
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"
    assert list(storage.rglob("*")) == []


def test_reviewer_cannot_create_source(db, client):
    headers = login_as(client, make_user(db, "reviewer", totp=True))
    response = client.post("/api/v1/sources", json=SOURCE, headers=headers)
    assert response.status_code == 403
    assert client.get("/api/v1/sources").status_code == 200


def test_reader_cannot_read(db, client):
    login_as(client, make_user(db, "reader"))
    assert client.get("/api/v1/sources").status_code == 403


def _no_form(monkeypatch):
    async def fail(self, *args, **kwargs):
        raise AssertionError("The body was parsed.")

    monkeypatch.setattr("starlette.requests.Request.form", fail)


def test_large_content_length_rejected_before_parsing(db, client, storage, monkeypatch):
    monkeypatch.setattr(service, "MAX_FILE_BYTES", 10)
    headers = _dev(db, client)
    edition = _edition(client, headers)
    _no_form(monkeypatch)
    response = client.post(
        f"/api/v1/editions/{edition['id']}/files",
        content=b"x",
        headers={
            **headers,
            "Content-Type": "multipart/form-data; boundary=b",
            "Content-Length": str(10 + 1024 * 1024 + 1),
        },
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"


def test_missing_content_length_rejected(db, client, storage, monkeypatch):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    _no_form(monkeypatch)

    def body():
        yield b"--b--\r\n"

    response = client.post(
        f"/api/v1/editions/{edition['id']}/files",
        content=body(),
        headers={**headers, "Content-Type": "multipart/form-data; boundary=b"},
    )
    assert response.status_code == 411
    assert response.json()["error"]["code"] == "length_required"
