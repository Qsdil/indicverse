import hashlib
import io
import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import get_session
from app.modules.audit.models import AuditEntry
from app.modules.register import service
from app.modules.register.models import Edition, Source, SourceFile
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


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (b"\x89PNG\r\n\x1a\nbody", "image/png"),
        (b"\xff\xd8\xff\xe0body", "image/jpeg"),
        (b"II*\x00body", "image/tiff"),
        (b"MM\x00*body", "image/tiff"),
    ],
)
def test_an_image_with_the_right_start_is_stored(db, client, storage, data, mime):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    response = _upload(client, headers, edition["id"], data, "a.img", mime)
    assert response.status_code == 201, response.text
    assert response.json()["size"] == len(data)


def test_a_file_that_is_too_large_in_a_later_chunk_is_rejected(db, client, storage, monkeypatch):
    monkeypatch.setattr(service, "CHUNK", 8)
    monkeypatch.setattr(service, "MAX_FILE_BYTES", 20)
    headers = _dev(db, client)
    edition = _edition(client, headers)
    # The first chunk is small enough. The limit is crossed in the third chunk.
    response = _upload(client, headers, edition["id"], PDF)
    assert response.status_code == 413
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


def test_list_the_files_of_an_edition(db, client, storage):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    url = f"/api/v1/editions/{edition['id']}/files"
    assert client.get(url).json() == []
    first = _upload(client, headers, edition["id"]).json()
    second = _upload(client, headers, edition["id"], b"text", "b.txt", "text/plain").json()
    files = client.get(url).json()
    assert [item["id"] for item in files] == [first["id"], second["id"]]
    assert set(files[0]) == {
        *("id", "edition_id", "file_name", "sha256", "mime", "size", "created_at")
    }
    missing = client.get(f"/api/v1/editions/{uuid.uuid4()}/files")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "not_found")
    login_as(client, make_user(db, "reader"))
    assert client.get(url).status_code == 403


@pytest.mark.parametrize(
    "mime", ["text/plain", "application/json", "application/xml", "application/pdf"]
)
def test_an_empty_file_is_refused(db, client, storage, mime):
    headers = _dev(db, client)
    response = _upload(client, headers, _edition(client, headers)["id"], b"", "a", mime)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "empty_file")
    assert list(storage.rglob("*")) == []


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("a\x00b.pdf", "ab.pdf"),
        ("a\r\n\x1b.pdf", "a.pdf"),
        ("\x00", "Not stated"),
        ("é.pdf", "é.pdf"),
    ],
)
def test_a_file_name_has_no_control_characters(raw, name):
    assert service.clean_file_name(raw) == name


def test_the_storage_path_is_relative(db, client, storage):
    headers = _dev(db, client)
    _upload(client, headers, _edition(client, headers)["id"])
    digest = hashlib.sha256(PDF).hexdigest()
    row = db.execute(select(SourceFile)).scalar_one()
    assert row.storage_path == f"{digest[:2]}/{digest}"
    assert service.file_path(row, str(storage)).read_bytes() == PDF
    # A value from before migration 0017.
    row.storage_path = str(storage / digest[:2] / digest)
    assert service.file_path(row, "/a/different/directory").read_bytes() == PDF


def _add_file(session, root, edition=None):
    """Add a file with the service. Without an edition, make one."""
    actor = make_user(session, "developer", totp=True)
    if edition is None:
        source = Source(code="T-29", title_en="T", period="ancient", area="gita_yoga")
        session.add(source)
        session.flush()
        edition = Edition(source_id=source.id, code="T-29-1", title="T")
        session.add(edition)
        session.flush()
    return service.add_file(
        session,
        actor,
        "developer",
        edition,
        stream=io.BytesIO(PDF),
        file_name="a.pdf",
        mime="application/pdf",
        storage_dir=str(root),
    )


@pytest.mark.parametrize("is_replaced", [False, True])
def test_a_rollback_removes_only_the_file_of_this_request(engine, tmp_path, is_replaced):
    requests = get_session()
    session = next(requests)
    path = service.file_path(_add_file(session, tmp_path), str(tmp_path))
    assert path.read_bytes() == PDF
    if is_replaced:
        # A different request stored the same content.
        other = tmp_path / "other"
        other.write_bytes(PDF)
        os.replace(other, path)
    with pytest.raises(RuntimeError):
        requests.throw(RuntimeError("The request failed."))
    assert path.exists() is is_replaced


def test_a_different_integrity_error_is_not_a_duplicate(db, tmp_path):
    with pytest.raises(IntegrityError):
        _add_file(db, tmp_path, Edition(id=uuid.uuid4()))
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []


def test_an_upload_deletes_old_temporary_files(db, client, storage):
    old, new = storage / "old.tmp", storage / "new.tmp"
    for path in (old, new):
        path.write_bytes(b"part")
    day_ago = time.time() - 25 * 60 * 60
    os.utime(old, (day_ago, day_ago))
    headers = _dev(db, client)
    assert _upload(client, headers, _edition(client, headers)["id"]).status_code == 201
    assert (old.exists(), new.exists()) == (False, True)


@pytest.mark.parametrize(
    ("length", "status"),
    [("\u00b2", 411), ("-1", 411), ("+5", 411), ("9" * 5000, 413), ("limit + 1", 413)],
)
def test_an_incorrect_content_length(db, client, storage, monkeypatch, length, status):
    monkeypatch.setattr(service, "MAX_FILE_BYTES", 10)
    headers = _dev(db, client)
    edition = _edition(client, headers)
    _no_form(monkeypatch)
    if length == "limit + 1":
        length = str(10 + 1024 * 1024 + 1)

    async def with_length(scope, receive, send):
        # TestClient cannot send each byte in a header.
        rest = [pair for pair in scope["headers"] if pair[0] != b"content-length"]
        length_header = (b"content-length", length.encode("latin-1"))
        await client.app({**scope, "headers": [*rest, length_header]}, receive, send)

    raw = TestClient(with_length, raise_server_exceptions=False, cookies=client.cookies)
    url = f"/api/v1/editions/{edition['id']}/files"
    assert raw.post(url, content=b"x", headers=headers).status_code == status


def test_a_content_length_at_the_limit_goes_to_the_parser(db, client, storage, monkeypatch):
    headers = _dev(db, client)
    edition = _edition(client, headers)
    monkeypatch.setattr(service, "MAX_FILE_BYTES", len(PDF))
    assert _upload(client, headers, edition["id"]).status_code == 201
    _no_form(monkeypatch)
    response = client.post(
        f"/api/v1/editions/{edition['id']}/files",
        content=b"x",
        headers={
            **headers,
            "Content-Type": "multipart/form-data; boundary=b",
            "Content-Length": str(len(PDF) + 1024 * 1024),
        },
    )
    # The route gives 400, because the test stops the parser.
    assert response.status_code == 400


def test_two_sources_cannot_have_the_same_alias(db, client):
    headers = _dev(db, client)

    def add(code, *aliases):
        body = {**SOURCE, "code": code, "aliases": list(aliases)}
        return client.post("/api/v1/sources", json=body, headers=headers)

    assert add("BG", "Gita", "Bhagavad Gita", "GITA").status_code == 201
    # The search ignores the case, the marks, and the spaces of an alias.
    for number, alias in enumerate(("gītā", "BhagavadGita", "bg")):
        response = add(f"X{number}", "Other", alias)
        assert response.status_code == 409, alias
        assert response.json()["error"]["code"] == "alias_exists"
        assert (response.json()["alias"], response.json()["source_code"]) == (alias, "BG")
    assert add("Gita", "Other").json()["error"]["code"] == "alias_exists"
    assert add("AG", "Anugita").status_code == 201
