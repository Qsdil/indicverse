"""Preview and import of the e-text parsers (Task 2b)."""

import uuid

import pytest
from sqlalchemy import select

from app.modules.audit.models import AuditEntry
from app.modules.intake import detect
from app.modules.intake.models import Page
from app.modules.jobs.service import run_one
from app.modules.review.models import ReviewItem
from app.modules.texts.models import Passage, PassagePage
from app.worker import HANDLERS
from tests.conftest import login_as, make_user
from tests.intake.files import make_pdf

PLAIN = "अ ब । क ख ॥ २.४७ ॥\n\nग घ ॥ २.४८ ॥\n".encode()
TEI = (
    '<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body><lg n="2.20"><l>अ</l><l>ब</l></lg>'
    "</body></text></TEI>"
).encode()


def _work(db):
    while run_one(db, HANDLERS) is not None:
        pass


@pytest.fixture
def upload(db, add):
    """Upload a file and run its intake."""

    def make(data, mime="text/plain"):
        file = add(data, mime)
        _work(db)
        return file

    return make


def _parse(file_id):
    return f"/api/v1/files/{file_id}/parse"


def _import(file_id):
    return f"/api/v1/files/{file_id}/import-parsed"


def _error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def test_preview_of_a_plain_text(db, client, upload):
    file = upload(PLAIN)
    login_as(client, make_user(db, "reviewer", totp=True))
    body = client.get(_parse(file.id)).json()
    assert body["kind"] == "etext"
    assert [p["ref"] for p in body["passages"]] == ["T 2.47", "T 2.48"]
    assert body["passages"][0]["padas"] == ["अ ब ।", "क ख"]
    assert (body["passages"][0]["chapter"], body["passages"][0]["verse"]) == (2, 47)
    assert body["issues"] == []
    assert body["ocr_pages"] == []


def test_preview_of_a_tei_file(db, client, upload):
    file = upload(TEI, "application/xml")
    login_as(client, make_user(db, "expert", totp=True))
    body = client.get(_parse(file.id)).json()
    assert [(p["ref"], p["padas"]) for p in body["passages"]] == [("T 2.20", ["अ", "ब"])]


def test_preview_shows_the_issues(db, client, upload):
    file = upload("अ ॥ १.१ ॥\nब ॥ 1.1 ॥\nक\n".encode())
    login_as(client, make_user(db, "developer", totp=True))
    body = client.get(_parse(file.id)).json()
    assert [(i["line"], i["code"]) for i in body["issues"]] == [
        (2, "duplicate_ref"),
        (3, "no_reference"),
    ]


def test_preview_roles(db, client, upload):
    file = upload(PLAIN)
    assert client.get(_parse(file.id)).status_code == 401
    login_as(client, make_user(db, "reader"))
    assert client.get(_parse(file.id)).status_code == 403
    login_as(client, make_user(db, "reviewer", totp=True))
    assert client.get(_parse(file.id)).status_code == 200
    assert client.get(_parse(uuid.uuid4())).status_code == 404


def test_preview_of_a_pdf_with_text_names_the_pages_for_ocr(db, client, upload):
    file = upload(
        make_pdf(
            "alpha beta gamma delta epsilon || 1.1 ||", None, "zeta eta theta iota kappa || 1.2 ||"
        ),
        "application/pdf",
    )
    assert file.kind == "pdf_text"
    login_as(client, make_user(db, "reviewer", totp=True))
    body = client.get(_parse(file.id)).json()
    assert [(p["ref"], p["page_number"]) for p in body["passages"]] == [("T 1.1", 1), ("T 1.2", 3)]
    assert body["ocr_pages"] == [2]
    assert body["kind"] == "pdf_text"


def test_preview_of_a_scan_needs_ocr(db, client, upload):
    file = upload(make_pdf(None), "application/pdf")
    login_as(client, make_user(db, "reviewer", totp=True))
    _error(client.get(_parse(file.id)), 409, "needs_ocr")


def test_preview_of_a_legacy_font_is_refused(db, client, upload, monkeypatch):
    monkeypatch.setattr(detect, "LEGACY_FONTS", ("helvetica",))
    file = upload(make_pdf("alpha beta gamma delta epsilon || 1.1 ||"), "application/pdf")
    login_as(client, make_user(db, "reviewer", totp=True))
    _error(client.get(_parse(file.id)), 409, "legacy_font")


def test_preview_before_the_intake_is_done(db, client, add):
    file = add(PLAIN, "text/plain")
    login_as(client, make_user(db, "reviewer", totp=True))
    _error(client.get(_parse(file.id)), 409, "intake_not_done")


def test_preview_of_a_json_file_is_refused(db, client, upload):
    file = upload(b"{}", "application/json")
    login_as(client, make_user(db, "reviewer", totp=True))
    _error(client.get(_parse(file.id)), 422, "unsupported_type")


def test_preview_of_bad_files_is_refused(db, client, upload):
    login_as(client, make_user(db, "reviewer", totp=True))
    bad_text = upload(b"\xff\xfe\x00 not utf-8 \xc0")
    _error(client.get(_parse(bad_text.id)), 422, "invalid_text")
    doctype = upload(
        b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>', "application/xml"
    )
    _error(client.get(_parse(doctype.id)), 422, "xml_not_allowed")


def test_import_parsed_opens_review_items(db, client, upload):
    file = upload(PLAIN)
    actor = make_user(db, "developer", totp=True)
    headers = login_as(client, actor)
    response = client.post(
        _import(file.id), json={"area": "gita_yoga", "refs": ["T 2.47"]}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"passages": 1}
    passage = db.execute(select(Passage)).scalar_one()
    assert (passage.ref, passage.chapter, passage.verse) == ("T 2.47", 2, 47)
    assert passage.padas == ["अ ब ।", "क ख"]
    assert (passage.status, passage.created_by) == ("draft", actor.id)
    item = db.execute(select(ReviewItem)).scalar_one()
    assert (item.item_type, item.item_id, item.area, item.status) == (
        "passage",
        passage.item_id,
        "gita_yoga",
        "open",
    )
    entry = db.execute(
        select(AuditEntry).where(AuditEntry.action == "intake.import_parsed")
    ).scalar_one()
    assert (entry.target_type, entry.target_id, entry.actor_id) == ("file", str(file.id), actor.id)
    assert entry.actor_role == "developer"


def test_a_passage_with_a_check_text_issue_can_be_imported(db, client, upload):
    """A person selected the passage, so the issue does not stop the import."""
    file = upload("अ ॥ १.१ ॥\nअथ द्वितीयः\n\nक ख ॥ १.२ ॥\n".encode())
    headers = login_as(client, make_user(db, "developer", totp=True))
    preview = client.get(_parse(file.id)).json()
    assert [i["code"] for i in preview["issues"]] == ["check_text"]
    body = {"area": "gita_yoga", "refs": ["T 1.2"]}
    assert client.post(_import(file.id), json=body, headers=headers).status_code == 200
    assert db.execute(select(Passage.padas)).scalar_one() == ["अथ द्वितीयः", "क ख"]


def test_import_parsed_from_a_pdf_and_from_tei(db, client, upload):
    headers = login_as(client, make_user(db, "superadmin", totp=True))
    pdf = upload(make_pdf("alpha beta gamma delta epsilon || 1.1 ||"), "application/pdf")
    tei = upload(TEI, "application/xml")
    for file, ref in ((pdf, "T 1.1"), (tei, "T 2.20")):
        body = {"area": "gita_yoga", "refs": [ref]}
        assert client.post(_import(file.id), json=body, headers=headers).status_code == 200
    assert {p.ref for p in db.execute(select(Passage)).scalars()} == {"T 1.1", "T 2.20"}


def test_import_parsed_keeps_the_pages_of_a_verse(db, client, upload):
    """P5: a passage from a PDF has a link to each of its pages. A plain text has no pages."""
    headers = login_as(client, make_user(db, "developer", totp=True))
    words = "alpha beta gamma delta epsilon"
    pdf = upload(
        make_pdf(f"{words} || 1.1 ||", f"{words} |", f"{words} || 1.2 ||"), "application/pdf"
    )
    plain = upload(PLAIN)
    for file, refs in ((pdf, ["T 1.1", "T 1.2"]), (plain, ["T 2.47"])):
        body = {"area": "gita_yoga", "refs": refs}
        assert client.post(_import(file.id), json=body, headers=headers).status_code == 200
    links = db.execute(
        select(Passage.ref, PassagePage.position, Page.number)
        .join(PassagePage, PassagePage.passage_item_id == Passage.item_id)
        .join(Page, Page.id == PassagePage.page_id)
        .order_by(Passage.ref, PassagePage.position)
    )
    assert [tuple(row) for row in links] == [("T 1.1", 1, 1), ("T 1.2", 1, 2), ("T 1.2", 2, 3)]


def test_import_roles_and_csrf(db, client, upload):
    file = upload(PLAIN)
    body = {"area": "gita_yoga", "refs": ["T 2.47"]}
    assert client.post(_import(file.id), json=body).status_code == 401
    headers = login_as(client, make_user(db, "reviewer", totp=True))
    assert client.post(_import(file.id), json=body, headers=headers).status_code == 403
    headers = login_as(client, make_user(db, "developer", totp=True))
    _error(client.post(_import(file.id), json=body), 403, "csrf")
    assert db.execute(select(Passage)).all() == []
    assert client.post(_import(uuid.uuid4()), json=body, headers=headers).status_code == 404


def test_import_with_an_unknown_ref_imports_nothing(db, client, upload):
    file = upload(PLAIN)
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"area": "gita_yoga", "refs": ["T 2.47", "T 9.9"]}
    response = client.post(_import(file.id), json=body, headers=headers)
    _error(response, 422, "unknown_ref")
    assert response.json()["ref"] == "T 9.9"
    assert db.execute(select(Passage)).all() == []
    assert db.execute(select(ReviewItem)).all() == []


@pytest.mark.parametrize("body", [{"area": "gita_yoga", "refs": []}, {"area": "gita_yoga"}])
def test_import_needs_refs(db, client, upload, body):
    file = upload(PLAIN)
    headers = login_as(client, make_user(db, "developer", totp=True))
    assert client.post(_import(file.id), json=body, headers=headers).status_code == 422
    assert db.execute(select(Passage)).all() == []


def test_import_with_an_unknown_area_is_refused(db, client, upload):
    file = upload(PLAIN)
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"area": "nothing", "refs": ["T 2.47"]}
    assert client.post(_import(file.id), json=body, headers=headers).status_code == 422


def test_a_second_import_of_the_same_ref_is_refused(db, client, upload):
    file = upload(PLAIN)
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"area": "gita_yoga", "refs": ["T 2.47"]}
    assert client.post(_import(file.id), json=body, headers=headers).status_code == 200
    again = {"area": "gita_yoga", "refs": ["T 2.47", "T 2.48"]}
    _error(client.post(_import(file.id), json=again, headers=headers), 409, "ref_exists")
    assert db.execute(select(Passage)).scalars().all()[0].ref == "T 2.47"
    assert len(db.execute(select(Passage)).all()) == 1


def test_a_ref_that_is_in_the_request_two_times_is_imported_one_time(db, client, upload):
    file = upload(PLAIN)
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"area": "gita_yoga", "refs": ["T 2.47", "T 2.47"]}
    response = client.post(_import(file.id), json=body, headers=headers)
    assert response.json() == {"passages": 1}


def test_import_of_a_scan_is_refused(db, client, upload):
    file = upload(make_pdf(None), "application/pdf")
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"area": "gita_yoga", "refs": ["T 1.1"]}
    _error(client.post(_import(file.id), json=body, headers=headers), 409, "needs_ocr")
