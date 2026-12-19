import json
import os
import stat
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app import cli
from app.config import get_settings
from app.errors import AppError
from app.main import create_app
from app.modules.audit.models import AuditEntry
from app.modules.audit.service import canonical_json
from app.modules.jobs.models import Job
from app.modules.register.models import Edition, Source
from app.modules.releases import signing
from app.modules.releases.models import Release
from app.modules.releases.service import (
    create_release,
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
    import_texts(db, data, author)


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
