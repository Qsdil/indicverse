import importlib.util
import json
from datetime import datetime
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.models import AuditEntry
from app.modules.register.models import Edition, Source
from app.modules.releases.service import content_sha256, create_release
from app.modules.review.models import ReviewItem
from app.modules.texts import service
from app.modules.texts.models import Passage, Translation
from tests.conftest import login_as, make_user

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"
ALIASES = ["BG", "Gita", "Bhagavad Gita", "गीता", "भगवद्गीता"]


@pytest.fixture
def data():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def edition(db):
    source = Source(code="BG", title_en="Bhagavad Gita", aliases=ALIASES, period="ancient")
    source.area = "gita_yoga"
    db.add(source)
    db.flush()
    edition = Edition(source_id=source.id, code="BG-SAMPLE", title="Sample")
    db.add(edition)
    db.flush()
    return edition


@pytest.fixture
def dev(db, client):
    return login_as(client, make_user(db, "developer", totp=True))


def _import(client, headers, data):
    return client.post("/api/v1/texts/import", json=data, headers=headers)


def test_import_creates_draft_rows(client, db, edition, dev, data):
    response = _import(client, dev, data)
    assert response.status_code == 200, response.text
    assert response.json() == {"passages": 3, "translations": 3, "commentaries": 0}
    rows = db.execute(select(Passage)).scalars().all()
    assert len(rows) == 3
    assert {r.status for r in rows} == {"draft"}
    assert {r.version for r in rows} == {1}
    assert {r.ref for r in rows} == {"BG 2.47", "BG 2.20", "BG 4.7"}
    assert db.execute(select(Translation)).scalars().first().status == "draft"
    actions = [a.action for a in db.execute(select(AuditEntry)).scalars()]
    assert "texts.import" in actions


def test_import_unknown_edition_rejected(client, edition, dev, data):
    data["edition_code"] = "NOPE"
    response = _import(client, dev, data)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "edition_not_found"


def test_import_bad_area_rejected(client, edition, dev, data):
    data["area"] = "cooking"
    assert _import(client, dev, data).status_code == 422


def test_import_unknown_ref_rolls_back(client, db, edition, dev, data):
    data["translations"][0]["ref"] = "BG 9.9"
    response = _import(client, dev, data)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unknown_ref"
    assert db.execute(select(Passage)).first() is None


def test_an_import_that_fails_after_the_rows_are_written_leaves_no_row(
    db, edition, dev, data, monkeypatch
):
    """All the rows of an import are in one transaction. A late error removes all of them (m40)."""
    from app.modules.texts import importer

    def broken(*args, **kwargs):
        raise RuntimeError("the audit write failed")

    monkeypatch.setattr(importer, "record", broken)
    actor = make_user(db, "developer", totp=True)
    with pytest.raises(RuntimeError), db.begin_nested():
        importer.import_texts(db, data, actor, "developer")
    assert db.execute(select(Passage)).first() is None
    assert db.execute(select(Translation)).first() is None
    assert db.execute(select(ReviewItem).where(ReviewItem.author_id == actor.id)).first() is None


def test_a_rejected_passage_keeps_its_ref(client, db, edition, dev, data):
    """The ref of a rejected passage is not free. The author edits the passage (m39)."""
    _import(client, dev, data)
    db.execute(text("UPDATE passages SET status = 'rejected'"))
    response = _import(client, dev, data)
    assert (response.status_code, response.json()["error"]["code"]) == (409, "ref_exists")


def test_import_twice_gives_ref_exists(client, edition, dev, data):
    assert _import(client, dev, data).status_code == 200
    response = _import(client, dev, data)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ref_exists"


def test_import_needs_developer(client, db, edition, data):
    headers = login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    assert _import(client, headers, data).status_code == 403


def test_import_opens_review_items(client, db, edition, dev, data):
    _import(client, dev, data)
    items = db.execute(select(ReviewItem)).scalars().all()
    assert len(items) == 6
    assert {i.area for i in items} == {"gita_yoga"}
    assert {i.status for i in items} == {"open"}


def test_iast_is_generated(client, db, edition, dev, data):
    _import(client, dev, data)
    row = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    assert row.iast.startswith("karmaṇy")
    assert row.text_dev.startswith("कर्मण्येवाधिकारस्ते मा फलेषु")


def _reviewer(db, client):
    return login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))


def _one(db, ref="BG 2.47"):
    return db.execute(select(Passage).where(Passage.ref == ref)).scalar_one()


def test_edit_creates_new_version(client, db, edition, dev, data):
    _import(client, dev, data)
    first = _one(db)
    headers = _reviewer(db, client)
    response = client.put(
        f"/api/v1/passages/{first.item_id}",
        json={"padas": ["कर्मण्येवाधिकारस्ते", "मा फलेषु"], "reason": "fix"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2
    db.refresh(first)
    assert first.version == 1 and first.status == "draft"
    new = db.execute(
        select(Passage).where(Passage.item_id == first.item_id, Passage.version == 2)
    ).scalar_one()
    assert new.status == "draft"
    assert new.ref == "BG 2.47" and new.chapter == 2 and new.verse == 47
    assert new.text_dev == "कर्मण्येवाधिकारस्ते मा फलेषु"
    assert new.edition_id == first.edition_id
    entry = db.execute(
        select(AuditEntry).where(AuditEntry.action == "texts.passage_edit")
    ).scalar_one()
    assert (entry.actor_role, entry.reason) == ("reviewer", "fix")
    review = db.execute(
        select(ReviewItem).where(ReviewItem.item_id == first.item_id, ReviewItem.version == 2)
    ).scalar_one()
    assert (review.status, review.item_type, review.area) == ("open", "passage", "gita_yoga")


def test_edit_twice_gives_draft_exists(client, db, edition, dev, data):
    _import(client, dev, data)
    item = _one(db).item_id
    headers = _reviewer(db, client)
    body = {"padas": ["अ"]}
    assert client.put(f"/api/v1/passages/{item}", json=body, headers=headers).status_code == 200
    again = client.put(f"/api/v1/passages/{item}", json=body, headers=headers)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "draft_exists"


def test_edit_validates_padas(client, db, edition, dev, data):
    _import(client, dev, data)
    item = _one(db).item_id
    headers = _reviewer(db, client)
    for padas in ([], ["x"] * 9, [""], ["x" * 501]):
        r = client.put(f"/api/v1/passages/{item}", json={"padas": padas}, headers=headers)
        assert r.status_code == 422


def test_edit_unknown_item_and_role(client, db, edition, dev, data):
    _import(client, dev, data)
    headers = _reviewer(db, client)
    missing = "00000000-0000-0000-0000-000000000000"
    r = client.put(f"/api/v1/passages/{missing}", json={"padas": ["अ"]}, headers=headers)
    assert r.status_code == 404
    item = _one(db).item_id
    r = client.put(f"/api/v1/passages/{item}", json={"padas": ["अ"]}, headers=dev)
    assert r.status_code == 403


def test_list_and_versions(client, db, edition, dev, data):
    _import(client, dev, data)
    item = _one(db).item_id
    headers = _reviewer(db, client)
    client.put(f"/api/v1/passages/{item}", json={"padas": ["अ"]}, headers=headers)
    listed = client.get("/api/v1/passages?edition=BG-SAMPLE&status=draft", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 4
    assert client.get("/api/v1/passages?status=released", headers=headers).json() == []
    versions = client.get(f"/api/v1/passages/{item}/versions", headers=headers).json()
    assert [v["version"] for v in versions] == [1, 2]


def test_list_needs_staff(client, db, edition):
    headers = login_as(client, make_user(db, "reader"))
    assert client.get("/api/v1/passages", headers=headers).status_code == 403
    fresh = TestClient(client.app)
    response = fresh.get("/api/v1/passages")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"


def test_fixture_has_no_telang_text():
    assert "telang" not in FIXTURE.read_text(encoding="utf-8").lower()


def _break_missing_ref(d):
    del d["passages"][0]["ref"]


def _break_padas_text(d):
    d["passages"][0]["padas"] = "not a list"


def _break_nine_padas(d):
    d["passages"][0]["padas"] = ["अ"] * 9


def _break_long_pada(d):
    d["passages"][0]["padas"] = ["अ" * 501]


def _break_chapter(d):
    d["passages"][0]["chapter"] = "two"


def _break_top_key(d):
    d["translation"] = d.pop("translations")


def _break_passage_key(d):
    d["passages"][0]["vers"] = 47


def _break_translation_key(d):
    d["translations"][0]["Translator"] = "A"


def _break_blank_pada(d):
    d["passages"][0]["padas"] = ["अ", " \t"]


def _break_pada_without_a_letter(d):
    d["passages"][0]["padas"] = ["॥ ४७ ॥"]


def _break_blank_ref(d):
    d["passages"][0]["ref"] = " "


def _break_long_ref(d):
    d["passages"][0]["ref"] = "B" * 101


def _break_blank_translation(d):
    d["translations"][0]["text"] = "\n"


def _break_nul(d):
    d["translations"][0]["text"] = "a\x00b"


def _break_no_texts(d):
    d["passages"] = d["translations"] = []


@pytest.mark.parametrize(
    "breaker",
    [
        *[_break_missing_ref, _break_padas_text, _break_nine_padas, _break_long_pada],
        *[_break_chapter, _break_top_key, _break_passage_key, _break_translation_key],
        *[_break_blank_pada, _break_pada_without_a_letter, _break_blank_ref, _break_long_ref],
        *[_break_blank_translation, _break_nul, _break_no_texts],
    ],
)
def test_malformed_import_gives_422(client, db, edition, dev, data, breaker):
    breaker(data)
    response = _import(client, dev, data)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_import"
    assert db.execute(select(Passage)).first() is None


def _decide(client, db, item_id, version, decision, note=None):
    item = db.execute(
        select(ReviewItem).where(ReviewItem.item_id == item_id, ReviewItem.version == version)
    ).scalar_one()
    response = client.post(
        f"/api/v1/review/{item.id}/decision",
        json={"decision": decision, "note": note},
        headers=_reviewer(db, client),
    )
    assert response.status_code == 200, response.text


def test_versions_show_the_reason_and_the_last_decision(client, db, edition, dev, data):
    _import(client, dev, data)
    item = _one(db).item_id
    for reason in ("fix", None):
        body = {"padas": ["अ"], "reason": reason}
        headers = _reviewer(db, client)
        response = client.put(f"/api/v1/passages/{item}", json=body, headers=headers)
        assert response.status_code == 200, response.text
        if reason:
            _decide(client, db, item, 2, "ask_expert", "Is this correct?")
            _decide(client, db, item, 2, "approve", "Good.")
            _decide(client, db, item, 2, "reject", "A sign is missing.")
    # A decision on a different verse must not show here.
    _decide(client, db, _one(db, "BG 2.20").item_id, 1, "reject", "A different verse.")
    _decide(client, db, item, 3, "add_detail", "A detail.")
    first, second, third = client.get(
        f"/api/v1/passages/{item}/versions", headers=_reviewer(db, client)
    ).json()
    assert [v["change_reason"] for v in (first, second, third)] == [None, "fix", None]
    assert all(v["created_at"] for v in (first, second, third))
    assert second["decision_note"] == "A sign is missing."
    assert second["decided_at"] >= second["created_at"]
    for version in (first, third):
        assert (version["decided_at"], version["decision_note"]) == (None, None)


def test_versions_show_the_release_date(client, db, edition, dev, data):
    _import(client, dev, data)
    item = _one(db).item_id
    _decide(client, db, item, 1, "approve")
    releaser = make_user(db, "superadmin", totp=True)
    release = create_release(db, [("passage", item, 1)], releaser, None)
    headers = _reviewer(db, client)
    client.put(f"/api/v1/passages/{item}", json={"padas": ["अ"]}, headers=headers)
    first, second = client.get(f"/api/v1/passages/{item}/versions", headers=headers).json()
    assert datetime.fromisoformat(first["released_at"]) == release.at
    assert second["released_at"] is None


def test_versions_read_the_decisions_with_one_query(client, db, edition, dev, data):
    _import(client, dev, data)
    item = _one(db).item_id
    headers = _reviewer(db, client)
    client.put(f"/api/v1/passages/{item}", json={"padas": ["अ"]}, headers=headers)
    statements = []

    def count(conn, cursor, statement, *rest):
        if "approvals" in statement:
            statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", count)
    try:
        response = client.get(f"/api/v1/passages/{item}/versions", headers=headers)
    finally:
        event.remove(connection, "before_cursor_execute", count)
    assert len(response.json()) == 2
    assert len(statements) == 1


def test_other_passage_routes_do_not_show_the_version_fields(client, db, edition, dev, data):
    _import(client, dev, data)
    listed = client.get("/api/v1/passages", headers=dev).json()
    assert not {"change_reason", "released_at", "decided_at", "decision_note"} & set(listed[0])


def test_the_change_reason_is_not_in_the_release_hash(client, db, edition, dev, data):
    _import(client, dev, data)
    row = _one(db)
    before = content_sha256(db, row)
    db.execute(text("UPDATE passages SET change_reason = 'new' WHERE id = :id"), {"id": row.id})
    db.refresh(row)
    assert row.change_reason == "new"
    assert content_sha256(db, row) == before


def test_migration_0014_adds_and_removes_the_change_reason(db):
    path = Path(__file__).resolve().parents[2] / "migrations/versions/0014_change_reason.py"
    migration = importlib.util.module_from_spec(
        spec := importlib.util.spec_from_file_location("migration_0014", path)
    )
    spec.loader.exec_module(migration)
    query = text(
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'passages' AND column_name = 'change_reason'"
    )
    with Operations.context(MigrationContext.configure(db.connection())):
        assert [tuple(row) for row in db.execute(query)] == [("text", "YES")]
        migration.downgrade()
        assert db.execute(query).all() == []
        migration.upgrade()
        assert [tuple(row) for row in db.execute(query)] == [("text", "YES")]


def test_an_invalid_import_names_the_field(client, edition, dev, data):
    data["passages"][1]["padas"] = [" "]
    data["translations"][0]["Translator"] = "A"
    body = _import(client, dev, data).json()
    assert body["error"]["code"] == "invalid_import"
    assert [tuple(item["loc"]) for item in body["detail"]] == [
        ("passages", 1, "padas", 0),
        ("translations", 0, "Translator"),
    ]
    assert all(item["msg"] for item in body["detail"])


def test_a_key_with_an_underscore_is_a_note(client, edition, dev, data):
    data["passages"][0]["_page"] = 12
    data["translations"][0]["_note"] = "checked"
    assert _import(client, dev, data).status_code == 200


def test_an_invalid_edit_has_an_error_code_and_the_field(client, db, edition, dev, data):
    _import(client, dev, data)
    url = f"/api/v1/passages/{_one(db).item_id}"
    for padas in ([" "], ["।"], ["अ\x00"]):
        response = client.put(url, json={"padas": padas}, headers=_reviewer(db, client))
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_request"
        assert response.json()["detail"][0]["loc"] == ["body", "padas", 0]


def test_a_parallel_edit_gives_draft_exists(client, db, edition, dev, data, monkeypatch):
    """The second request read the old version before the first request made the new one."""
    _import(client, dev, data)
    first = _one(db)
    editor = make_user(db, "reviewer", area="gita_yoga", totp=True)
    service.edit_passage(db, first.item_id, ["अ"], editor, "reviewer")
    execute = Session.execute

    def old_read(self, statement, *args, **kwargs):
        if "ORDER BY passages.version DESC" in str(statement):
            statement = statement.where(Passage.version == 1)
        return execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", old_read)
    with pytest.raises(AppError) as error:
        service.edit_passage(db, first.item_id, ["आ"], editor, "reviewer")
    assert (error.value.status, error.value.code) == (409, "draft_exists")


def test_an_unknown_status_gives_422(client, db, edition, dev):
    assert client.get("/api/v1/passages?status=open", headers=dev).status_code == 422
    assert client.get("/api/v1/passages?status=replaced", headers=dev).status_code == 200
