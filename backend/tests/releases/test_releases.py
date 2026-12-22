import json
import os
import stat
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import bindparam, event, select, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.exc import IntegrityError

from app import cli
from app.config import get_settings
from app.errors import AppError
from app.main import create_app
from app.modules.audit.models import AuditEntry
from app.modules.audit.service import canonical_json
from app.modules.auth.models import User
from app.modules.jobs.models import Job
from app.modules.register.models import Edition, Source
from app.modules.releases import signing
from app.modules.releases.models import Release
from app.modules.releases.service import (
    _page_links,
    _passage_refs,
    create_release,
    list_candidates,
    public_passages,
    public_translations,
    verify_all_releases,
)
from app.modules.review.models import ReviewItem
from app.modules.review.service import decide
from app.modules.texts.importer import import_texts
from app.modules.texts.models import Passage, Translation
from app.modules.texts.service import edit_passage
from tests.conftest import login_as, make_user

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"
AREA = "gita_yoga"


@pytest.fixture
def edition(db):
    source = Source(code="BG", title_en="Bhagavad Gita", aliases=["BG"], period="ancient")
    source.area = AREA
    db.add(source)
    db.flush()
    edition = Edition(source_id=source.id, code="BG-SAMPLE", title="Sample")
    db.add(edition)
    db.flush()
    return edition


@pytest.fixture
def author(db):
    return make_user(db, "developer", totp=True)


@pytest.fixture
def reviewer(db):
    return make_user(db, "reviewer", area=AREA, totp=True)


@pytest.fixture
def releaser(db):
    return make_user(db, "superadmin", totp=True)


@pytest.fixture
def imported(db, edition, author):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    import_texts(db, data, author, "developer")


def _passage(db, ref="BG 2.47", version=1):
    return db.execute(
        select(Passage).where(Passage.ref == ref, Passage.version == version)
    ).scalar_one()


def _translation(db, passage):
    return db.execute(
        select(Translation).where(Translation.passage_item_id == passage.item_id)
    ).scalar_one()


def _approve(db, approver, item_type, row):
    item = db.execute(
        select(ReviewItem).where(
            ReviewItem.item_type == item_type,
            ReviewItem.item_id == row.item_id,
            ReviewItem.version == row.version,
        )
    ).scalar_one()
    decide(db, item.id, approver, "approve", None)
    db.refresh(row)
    assert row.status == "approved"


def _ref(item_type, row):
    return (item_type, row.item_id, row.version)


def _public_passage_ids(db):
    return {(p.item_id, p.version) for p in db.execute(public_passages(db)).scalars()}


def _public_translation_ids(db):
    return {(t.item_id, t.version) for t in db.execute(public_translations(db)).scalars()}


def _actions(db, action):
    entries = db.execute(select(AuditEntry).where(AuditEntry.action == action)).scalars()
    return [entry.target_id for entry in entries]


def test_release_marks_items_released(client, db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    headers = login_as(client, releaser)
    body = {
        "items": [{"type": "passage", "item_id": str(passage.item_id), "version": 1}],
        "note": "First release.",
    }
    response = client.post("/api/v1/releases", json=body, headers=headers)
    assert response.status_code == 201, response.text
    release = db.get(Release, response.json()["id"])
    db.refresh(passage)
    assert passage.status == "released"
    assert passage.release_id == release.id
    assert release.valid is True
    assert release.note == "First release."
    assert release.releaser_id == releaser.id
    assert release.manifest["items"][0]["item_id"] == str(passage.item_id)
    assert release.manifest["releaser_id"] == str(releaser.id)
    assert signing.verify(release.manifest, release.signature)
    assert _public_passage_ids(db) == {(passage.item_id, 1)}
    assert _actions(db, "release.create") == [str(release.id)]
    listed = client.get("/api/v1/releases", headers=headers)
    assert listed.status_code == 200
    assert [r["id"] for r in listed.json()] == [str(release.id)]


def test_release_queues_embed_job(db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    create_release(db, [_ref("passage", passage)], releaser, None)
    job = db.execute(select(Job).where(Job.type == "embed_items")).scalar_one()
    assert job.status == "queued"
    assert job.payload == {"items": [["passage", str(passage.item_id), 1]]}


def test_releaser_not_independent(client, db, imported, releaser):
    passage = _passage(db)
    _approve(db, releaser, "passage", passage)
    headers = login_as(client, releaser)
    body = {"items": [{"type": "passage", "item_id": str(passage.item_id), "version": 1}]}
    response = client.post("/api/v1/releases", json=body, headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "releaser_not_independent"
    db.refresh(passage)
    assert passage.status == "approved"


def test_author_cannot_release(db, edition, reviewer, releaser):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    import_texts(db, data, releaser, "superadmin")
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    with pytest.raises(AppError) as error:
        create_release(db, [_ref("passage", passage)], releaser, None)
    assert error.value.status == 403
    assert error.value.code == "releaser_not_independent"


def test_only_superadmin_can_release(client, db, imported, reviewer):
    passage = _passage(db)
    headers = login_as(client, reviewer)
    body = {"items": [{"type": "passage", "item_id": str(passage.item_id), "version": 1}]}
    assert client.get("/api/v1/releases", headers=headers).status_code == 403
    assert client.get("/api/v1/releases/candidates", headers=headers).status_code == 403
    assert client.post("/api/v1/releases", json=body, headers=headers).status_code == 403


def test_unapproved_item_rejected(client, db, imported, releaser):
    passage = _passage(db)
    headers = login_as(client, releaser)
    body = {"items": [{"type": "passage", "item_id": str(passage.item_id), "version": 1}]}
    response = client.post("/api/v1/releases", json=body, headers=headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_approved"


def test_unknown_item_not_found(db, imported, releaser):
    with pytest.raises(AppError) as error:
        create_release(db, [("passage", uuid.uuid4(), 1)], releaser, None)
    assert (error.value.status, error.value.code) == (404, "not_found")


def test_empty_and_duplicate_items_rejected(client, db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    headers = login_as(client, releaser)
    item = {"type": "passage", "item_id": str(passage.item_id), "version": 1}
    empty = client.post("/api/v1/releases", json={"items": []}, headers=headers)
    assert empty.status_code == 422
    double = client.post("/api/v1/releases", json={"items": [item, item]}, headers=headers)
    assert double.status_code == 422
    long_note = client.post(
        "/api/v1/releases", json={"items": [item], "note": "x" * 2001}, headers=headers
    )
    assert long_note.status_code == 422
    with pytest.raises(AppError) as error:
        create_release(db, [], releaser, None)
    assert error.value.status == 422


def test_translation_needs_released_passage(db, imported, reviewer, releaser):
    passage = _passage(db)
    translation = _translation(db, passage)
    _approve(db, reviewer, "passage", passage)
    _approve(db, reviewer, "translation", translation)
    with pytest.raises(AppError) as error:
        create_release(db, [_ref("translation", translation)], releaser, None)
    assert (error.value.status, error.value.code) == (409, "passage_not_released")
    create_release(db, [_ref("translation", translation), _ref("passage", passage)], releaser, None)
    assert _public_translation_ids(db) == {(translation.item_id, 1)}


def test_tampered_release_is_excluded(db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    release = create_release(db, [_ref("passage", passage)], releaser, None)
    db.execute(
        text(
            "UPDATE releases SET manifest = jsonb_set(manifest, '{releaser_id}', '\"x\"')"
            " WHERE id = :id"
        ),
        {"id": release.id},
    )
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    db.refresh(release)
    assert release.valid is False
    assert _public_passage_ids(db) == set()
    assert _actions(db, "release.invalid") == [str(release.id)]


def test_content_tamper_is_excluded(db, imported, reviewer, releaser):
    passage = _passage(db)
    translation = _translation(db, passage)
    _approve(db, reviewer, "passage", passage)
    _approve(db, reviewer, "translation", translation)
    release = create_release(
        db, [_ref("passage", passage), _ref("translation", translation)], releaser, None
    )
    assert verify_all_releases(db) == []
    db.execute(
        text("UPDATE passages SET padas = '[\"changed\"]' WHERE id = :id"), {"id": passage.id}
    )
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert _public_passage_ids(db) == set()
    assert _public_translation_ids(db) == set()


def test_the_queries_for_many_passages_use_one_parameter(db):
    """Postgres accepts 65,535 parameters. A release can have more texts than this (Minor 4)."""
    many = {uuid.uuid4() for _ in range(70_000)}
    assert _passage_refs(db, many) == {}
    assert _page_links(db, many) == {}


def test_the_refs_of_known_passages_are_found(db, imported):
    passage = _passage(db)
    assert _passage_refs(db, {passage.item_id, uuid.uuid4()}) == {passage.item_id: "BG 2.47"}


def test_a_changed_manifest_hash_alone_invalidates_the_release(db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    release = create_release(db, [_ref("passage", passage)], releaser, None)
    db.execute(
        text("UPDATE releases SET manifest_sha256 = repeat('0', 64) WHERE id = :id"),
        {"id": release.id},
    )
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert _invalid_reason(db) == "The hash does not match the manifest."
    assert _public_passage_ids(db) == set()


@pytest.mark.parametrize(
    "items",
    [
        "null",
        "[1]",
        '[{"type": "passage"}]',
        '[{"type": "passage", "version": "1", "item_id": "x"}]',
    ],
)
def test_a_signed_manifest_with_a_wrong_form_invalidates_the_release(
    db, imported, reviewer, releaser, items
):
    """m122: the signature is correct, but the structure is not."""
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    release = create_release(db, [_ref("passage", passage)], releaser, None)
    manifest = {**release.manifest, "items": json.loads(items)}
    release.manifest = manifest
    release.manifest_sha256 = signing.manifest_sha256(manifest)
    release.signature = signing.sign(manifest)
    db.flush()
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert _invalid_reason(db) == "The manifest does not have the correct form."


def test_the_check_at_the_start_stays_after_the_commit(engine, monkeypatch):
    """A release that fails at the start stays not valid after the commit (m56)."""
    from sqlalchemy.orm import Session

    from app.modules.releases import service

    with Session(engine) as session:
        release = Release(
            manifest={"items": []},
            manifest_sha256="0" * 64,
            signature="not a signature",
            releaser_id=make_user(session, "superadmin", totp=True).id,
        )
        session.add(release)
        session.commit()
        release_id, user_id = release.id, release.releaser_id
    monkeypatch.setattr(service, "record", lambda *args, **kwargs: None)
    try:
        with TestClient(create_app()):
            pass
        with Session(engine) as session:
            assert session.get(Release, release_id).valid is False
    finally:
        with Session(engine) as session:
            session.delete(session.get(Release, release_id))
            session.delete(session.get(User, user_id))
            session.commit()


def test_row_outside_manifest_invalidates_release(db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    release = create_release(db, [_ref("passage", passage)], releaser, None)
    other = _passage(db, "BG 4.7")
    db.execute(
        text("UPDATE passages SET status = 'released', release_id = :rid WHERE id = :id"),
        {"rid": release.id, "id": other.id},
    )
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert _public_passage_ids(db) == set()


def test_new_version_replaces_old(db, imported, reviewer, releaser):
    other_reviewer = make_user(db, "reviewer", area=AREA, totp=True)
    v1 = _passage(db)
    _approve(db, reviewer, "passage", v1)
    first = create_release(db, [_ref("passage", v1)], releaser, None)
    v2 = edit_passage(db, v1.item_id, ["नव पाद ।", "द्वितीय ॥"], reviewer, "reviewer")
    _approve(db, other_reviewer, "passage", v2)
    second = create_release(db, [_ref("passage", v2)], releaser, None)
    db.refresh(v1)
    db.refresh(v2)
    assert v1.status == "replaced"
    assert v1.release_id == first.id
    assert v2.status == "released"
    assert v2.release_id == second.id
    assert _public_passage_ids(db) == {(v1.item_id, 2)}
    assert verify_all_releases(db) == []


def test_candidates_lists_approved_items(client, db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    headers = login_as(client, releaser)
    response = client.get("/api/v1/releases/candidates", headers=headers)
    assert response.status_code == 200
    assert response.json() == [
        {"type": "passage", "item_id": str(passage.item_id), "version": 1, "ref": "BG 2.47"}
    ]
    create_release(db, [_ref("passage", passage)], releaser, None)
    assert client.get("/api/v1/releases/candidates", headers=headers).json() == []


def test_generate_key_mode_and_no_overwrite(tmp_path):
    path = tmp_path / "keys" / "key.pem"
    signing.generate_key(str(path))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        signing.generate_key(str(path))
    assert path.read_bytes() == before


def test_verify_rejects_bad_signatures():
    manifest = {"items": [], "at": "2026-12-18T00:00:00+00:00", "releaser_id": "a"}
    signature = signing.sign(manifest)
    assert signing.verify(manifest, signature)
    assert not signing.verify({**manifest, "releaser_id": "b"}, signature)
    assert not signing.verify(manifest, "not base64 !!!")
    assert not signing.verify(manifest, "")
    assert (
        signing.manifest_sha256(manifest)
        == __import__("hashlib").sha256(canonical_json(manifest).encode("utf-8")).hexdigest()
    )


def test_cli_gen_signing_key(tmp_path, monkeypatch, capsys):
    path = tmp_path / "cli" / "key.pem"
    monkeypatch.setenv("JG_SIGNING_KEY_PATH", str(path))
    get_settings.cache_clear()
    try:
        assert cli.main(["gen-signing-key"]) == 0
        assert path.exists()
        before = path.read_bytes()
        assert cli.main(["gen-signing-key"]) == 1
        assert "exists" in capsys.readouterr().err
        assert path.read_bytes() == before
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_startup_needs_signing_key(tmp_path, monkeypatch):
    missing = tmp_path / "missing.pem"
    monkeypatch.setenv("JG_SIGNING_KEY_PATH", str(missing))
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="Signing key not found at") as error:
            with TestClient(create_app()):
                pass
        assert "python -m app.cli gen-signing-key" in str(error.value)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_startup_verifies_releases(monkeypatch):
    import app.main

    calls = []
    monkeypatch.setattr(app.main, "verify_all_releases", lambda session: calls.append(session))
    with TestClient(create_app()):
        pass
    assert len(calls) == 1


def _release_two_versions(db, reviewer, releaser):
    other_reviewer = make_user(db, "reviewer", area=AREA, totp=True)
    v1 = _passage(db)
    _approve(db, reviewer, "passage", v1)
    create_release(db, [_ref("passage", v1)], releaser, None)
    v2 = edit_passage(db, v1.item_id, ["नव पाद ।", "द्वितीय ॥"], reviewer, "reviewer")
    _approve(db, other_reviewer, "passage", v2)
    return v1, v2, other_reviewer


def test_two_released_versions_rejected_by_database(db, imported, reviewer, releaser):
    v1, v2, _ = _release_two_versions(db, reviewer, releaser)
    create_release(db, [_ref("passage", v2)], releaser, None)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.execute(
                text("UPDATE passages SET status = 'released' WHERE id = :id"), {"id": v1.id}
            )


def test_older_version_rejected(db, imported, reviewer, releaser):
    v1, v2, other_reviewer = _release_two_versions(db, reviewer, releaser)
    v3 = edit_passage(db, v1.item_id, ["तृतीय पाद ।", "अन्त्य ॥"], other_reviewer, "reviewer")
    _approve(db, reviewer, "passage", v3)
    create_release(db, [_ref("passage", v3)], releaser, None)
    for row in (v2, v3):
        with pytest.raises(AppError) as error:
            create_release(db, [_ref("passage", row)], releaser, None)
        assert (error.value.status, error.value.code) == (409, "older_version")
    db.refresh(v2)
    assert v2.status == "approved"
    assert _public_passage_ids(db) == {(v1.item_id, 3)}


def test_the_candidates_do_not_list_a_version_older_than_the_released_one(
    db, imported, reviewer, releaser
):
    v1, v2, other_reviewer = _release_two_versions(db, reviewer, releaser)
    v3 = edit_passage(db, v1.item_id, ["तृतीय पाद ।", "अन्त्य ॥"], other_reviewer, "reviewer")
    _approve(db, reviewer, "passage", v3)
    assert {row["version"] for row in list_candidates(db)} == {2, 3}
    create_release(db, [_ref("passage", v3)], releaser, None)
    db.refresh(v2)
    assert v2.status == "approved"
    assert list_candidates(db) == []


def test_create_release_reads_the_current_status(db, imported, reviewer, releaser):
    """An old object in the session must not hide the change of a different request."""
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    db.execute(text("UPDATE passages SET status = 'rejected' WHERE id = :id"), {"id": passage.id})
    assert passage.status == "approved"
    with pytest.raises(AppError) as error:
        create_release(db, [_ref("passage", passage)], releaser, None)
    assert error.value.code == "not_approved"


def _invalid_reason(db):
    query = select(AuditEntry.reason).where(AuditEntry.action == "release.invalid")
    return db.execute(query).scalar_one()


@pytest.mark.parametrize(
    "change, reason",
    [
        ("releaser_id = :user", "releaser"),
        ("at = at + interval '1 second'", "date"),
        ("note = 'A different note.'", "note"),
        ("note = NULL", "note"),
        ("manifest_sha256 = repeat('0', 64)", "hash"),
        ("signature = ''", "signature"),
        ("manifest = jsonb_set(manifest, '{note}', '\"x\"'), note = 'x'", "signature"),
    ],
)
def test_each_signed_column_is_compared(db, imported, reviewer, releaser, change, reason):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    release = create_release(db, [_ref("passage", passage)], releaser, "The correct note.")
    db.expire_all()
    assert verify_all_releases(db) == []
    db.execute(
        text(f"UPDATE releases SET {change} WHERE id = :id AND :user IS NOT NULL").bindparams(
            bindparam("user", type_=UUID(as_uuid=True))
        ),
        {"id": release.id, "user": reviewer.id},
    )
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert reason in _invalid_reason(db)
    assert _public_passage_ids(db) == set()


def test_the_audit_gives_the_cause_for_changed_texts(db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    create_release(db, [_ref("passage", passage)], releaser, None)
    db.execute(text("UPDATE passages SET text_dev = 'x' WHERE id = :id"), {"id": passage.id})
    db.expire_all()
    verify_all_releases(db)
    assert "text" in _invalid_reason(db)


def test_a_release_without_a_signed_note_stays_valid(db, imported, reviewer, releaser):
    """The releases of the earlier versions have no note in the manifest."""
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    release = create_release(db, [_ref("passage", passage)], releaser, "An old note.")
    manifest = {key: value for key, value in release.manifest.items() if key != "note"}
    release.manifest = manifest
    release.manifest_sha256 = signing.manifest_sha256(manifest)
    release.signature = signing.sign(manifest)
    db.flush()
    db.expire_all()
    assert verify_all_releases(db) == []


@pytest.fixture
def key_path(tmp_path, monkeypatch):
    path = tmp_path / "new" / "key.pem"
    monkeypatch.setenv("JG_SIGNING_KEY_PATH", str(path))
    get_settings.cache_clear()
    yield path
    monkeypatch.undo()
    get_settings.cache_clear()


def test_a_new_key_directory_is_private(key_path):
    signing.generate_key(str(key_path))
    assert stat.S_IMODE(key_path.parent.stat().st_mode) == 0o700


def test_a_failed_write_leaves_no_key_file(key_path, monkeypatch):
    def fail(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(signing.os, "fdopen", fail)
    with pytest.raises(OSError, match="No space"):
        signing.generate_key(str(key_path))
    assert not key_path.exists()


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o666])
def test_a_key_that_other_users_can_read_is_refused(key_path, mode):
    signing.generate_key(str(key_path))
    key_path.chmod(mode)
    with pytest.raises(RuntimeError, match="chmod 600"):
        signing.load_private_key()


@pytest.mark.parametrize("data", [b"", b"not a key", b"-----BEGIN PRIVATE KEY-----\nAAAA\n"])
def test_a_damaged_key_gives_a_clear_error(key_path, data):
    key_path.parent.mkdir()
    key_path.touch(mode=0o600)
    key_path.write_bytes(data)
    with pytest.raises(RuntimeError, match="not a correct private key"):
        signing.load_private_key()


def test_a_key_with_a_password_gives_a_clear_error(key_path):
    key_path.parent.mkdir()
    key_path.touch(mode=0o600)
    key_path.write_bytes(
        Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b"password"),
        )
    )
    with pytest.raises(RuntimeError, match="not a correct private key"):
        signing.load_private_key()


def test_a_key_that_the_program_cannot_read_gives_a_clear_error(key_path):
    key_path.mkdir(parents=True, mode=0o700)  # A directory is at the path of the key.
    with pytest.raises(RuntimeError, match="cannot read the signing key"):
        signing.load_private_key()


def test_the_key_file_is_read_one_time(key_path, monkeypatch):
    signing.generate_key(str(key_path))
    first = signing.load_private_key()
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("The file is read again."))
    assert signing.load_private_key() is first


def test_the_releases_show_the_name_of_the_releaser(client, db, imported, reviewer, releaser):
    passage = _passage(db)
    _approve(db, reviewer, "passage", passage)
    releaser.display_name = "Asha Rao"
    headers = login_as(client, releaser)
    item = {"type": "passage", "item_id": str(passage.item_id), "version": 1}
    created = client.post("/api/v1/releases", json={"items": [item]}, headers=headers).json()
    listed = client.get("/api/v1/releases").json()[0]
    for release in (created, listed):
        assert (release["releaser_id"], release["releaser_name"]) == (str(releaser.id), "Asha Rao")


def test_the_check_of_a_release_does_not_need_a_query_for_each_text(
    db, imported, reviewer, releaser
):
    """With 50,000 verses, one query for each text stopped the start of the api for minutes."""
    passage = _passage(db)
    translation = _translation(db, passage)
    _approve(db, reviewer, "passage", passage)
    _approve(db, reviewer, "translation", translation)
    create_release(db, [_ref("passage", passage), _ref("translation", translation)], releaser, None)
    db.expire_all()
    statements = []
    connection = db.connection()

    def count(conn, cursor, statement, *rest):
        statements.append(statement)

    event.listen(connection, "before_cursor_execute", count)
    try:
        assert verify_all_releases(db) == []
    finally:
        event.remove(connection, "before_cursor_execute", count)
    # The releases, one query for each table of the three text types and of the knowledge items,
    # and the references of the notes.
    assert len(statements) == 7
