"""Passages from approved page text, and their links to the pages."""

import hashlib
import uuid

import pytest
from sqlalchemy import select

from app.errors import AppError
from app.modules.audit.models import AuditEntry
from app.modules.audit.service import canonical_json
from app.modules.intake.models import Page
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.review import service as review
from app.modules.review.models import ReviewItem
from app.modules.texts.models import Passage, PassagePage, TextVersion
from app.modules.texts.page_text import save_page_text
from app.modules.texts.segment import MAX_SEGMENT_PAGES, segment_pages
from app.modules.texts.service import edit_passage
from tests.conftest import login_as, make_user

AREA = "gita_yoga"


class Book:
    """A scanned file with one page for each text. The text None gives a page with no version."""

    def __init__(self, db, *texts):
        self.db = db
        self.author = make_user(db, "developer", totp=True)
        self.reviewer = make_user(db, "reviewer", area=AREA, totp=True)
        source = Source(code="T", title_en="T", period="a", area=AREA)
        db.add(source)
        db.flush()
        edition = Edition(source_id=source.id, code="T-1", title="T")
        db.add(edition)
        db.flush()
        file = SourceFile(
            edition_id=edition.id,
            file_name="book.pdf",
            sha256=uuid.uuid4().hex * 2,
            mime="application/pdf",
            size=1,
            storage_path="aa/a",
            page_count=len(texts),
        )
        db.add(file)
        db.flush()
        self.file_id = file.id
        self.pages = [
            Page(file_id=file.id, number=n, image_path="x", width=1, height=1, text_source="ocr")
            for n in range(1, len(texts) + 1)
        ]
        db.add_all(self.pages)
        db.flush()
        for number, text in enumerate(texts, start=1):
            if text is not None:
                self.approve(self.save(number, text))

    def save(self, number, text, base_version=None) -> TextVersion:
        return save_page_text(
            self.db,
            self.pages[number - 1].id,
            text=text,
            origin="edited",
            base_version=base_version,
            actor=self.author,
            reason=None,
        )

    def approve(self, version) -> None:
        item = self.db.execute(
            select(ReviewItem).where(
                ReviewItem.item_id == version.item_id, ReviewItem.version == version.version
            )
        ).scalar_one()
        review.decide(self.db, item.id, self.reviewer, "approve", None)

    def segment(self, page_from, page_to):
        return segment_pages(self.db, self.file_id, page_from, page_to)

    def links(self, ref) -> list[tuple[int, int]]:
        """Give the position and the page number of each page of a passage."""
        rows = self.db.execute(
            select(PassagePage.position, Page.number)
            .join(Page, Page.id == PassagePage.page_id)
            .join(Passage, Passage.item_id == PassagePage.passage_item_id)
            .where(Passage.ref == ref)
            .order_by(PassagePage.position)
        )
        return [tuple(row) for row in rows]


def _post(client, headers, file_id, page_from, page_to, refs, **other):
    body = {"page_from": page_from, "page_to": page_to, "area": AREA, "refs": refs} | other
    return client.post(f"/api/v1/files/{file_id}/passages", json=body, headers=headers)


def _error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def _codes(result):
    return [issue.code for issue in result.issues]


def _nothing_imported(db):
    for model in (Passage, PassagePage):
        assert db.execute(select(model)).all() == []


@pytest.fixture
def dev(db, client):
    return login_as(client, make_user(db, "developer", totp=True))


def test_verse_across_two_pages(db, client, dev):
    book = Book(db, "अ ॥ १.१ ॥\nक ख ।", "ग घ ॥ १.२ ॥\nच ॥ १.३ ॥")
    response = _post(client, dev, book.file_id, 1, 2, ["T 1.2", "T 1.3"])
    assert response.status_code == 200, response.text
    assert response.json() == {"passages": 2, "issues": []}
    assert book.links("T 1.2") == [(1, 1), (2, 2)]
    assert book.links("T 1.3") == [(1, 2)]
    passage = db.execute(select(Passage).where(Passage.ref == "T 1.2")).scalar_one()
    assert passage.padas == ["क ख ।", "ग घ"]
    assert (passage.chapter, passage.verse, passage.status) == (1, 2, "draft")
    item = db.execute(select(ReviewItem).where(ReviewItem.item_id == passage.item_id)).scalar_one()
    assert (item.item_type, item.status, item.area) == ("passage", "open", AREA)
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "texts.segment")).scalar_one()
    assert (entry.target_type, entry.target_id) == ("file", str(book.file_id))
    assert entry.actor_role == "developer"
    after = {"page_from": 1, "page_to": 2, "area": AREA, "refs": ["T 1.2", "T 1.3"]}
    after["issues"] = []
    assert entry.after_hash == hashlib.sha256(canonical_json(after).encode()).hexdigest()


def test_a_verse_has_only_the_pages_with_its_text(db):
    """The marker is a part of the verse. A blank page and a page number are not."""
    book = Book(db, "अ ।", "", "१२", "क ।", "॥ १.१ ॥\nख ॥ १.२ ॥")
    first, second = book.segment(1, 5).passages
    assert (first.page_number, first.pages) == (1, [1, 4, 5])
    assert (second.page_number, second.pages) == (5, [5])


def test_unapproved_page_is_refused(db, client, dev):
    book = Book(db, "अ ॥ १.१ ॥", None, "क ॥ १.२ ॥")
    response = _post(client, dev, book.file_id, 1, 3, ["T 1.1"])
    _error(response, 409, "page_not_approved")
    assert response.json()["page_number"] == 2
    # A draft is not an approved text.
    book.save(2, "ख")
    _error(_post(client, dev, book.file_id, 1, 3, ["T 1.1"]), 409, "page_not_approved")
    _nothing_imported(db)
    assert _post(client, dev, book.file_id, 1, 1, ["T 1.1"]).status_code == 200


def test_a_newer_draft_does_not_change_the_text(db):
    book = Book(db, "अ ॥ १.१ ॥")
    book.save(1, "क ॥ १.१ ॥", base_version=1)
    assert book.segment(1, 1).passages[0].padas == ["अ"]


def test_segment_text_is_unchanged(db, client, dev):
    """A hyphen or a danda at the end of a page, a Vedic accent, and a joiner stay."""
    lines = ["कर्मण्ये\u200dवाधि-", "कार\u0951स्ते ।", "मा फ\u093c\u0932ेषु  कदाचन"]
    book = Book(db, lines[0], lines[1], lines[2] + " ॥ २.४७ ॥")
    assert _post(client, dev, book.file_id, 1, 3, ["T 2.47"]).status_code == 200
    passage = db.execute(select(Passage)).scalar_one()
    assert passage.padas == lines
    assert passage.text_dev == " ".join(lines)
    assert book.links("T 2.47") == [(1, 1), (2, 2), (3, 3)]


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_the_line_end_of_a_page_is_not_a_blank_line(db, end):
    book = Book(db, f"अ ।{end}", "क ॥ १.१ ॥")
    assert book.segment(1, 2).issues == []


def test_a_blank_line_in_a_verse_gives_check_text(db):
    book = Book(db, "अ ।\n\n", "क ॥ १.१ ॥")
    assert _codes(book.segment(1, 2)) == ["check_text"]


CUT = ("अ ॥ १.१ ॥\nक ख ।", "ग घ ॥ १.२ ॥\nच ।", "छ ॥ १.३ ॥")


def test_a_verse_that_the_start_cuts_gives_check_text(db, client, dev):
    book = Book(db, *CUT)
    result = book.segment(2, 3)
    assert [(i.line, i.code, i.text) for i in result.issues] == [(1, "check_text", "ग घ")]
    assert [p.ref for p in result.passages] == ["T 1.2", "T 1.3"]
    response = _post(client, dev, book.file_id, 2, 3, ["T 1.3"])
    assert response.json()["issues"] == [{"line": 1, "code": "check_text", "text": "ग घ"}]
    # The audit record has the line and the code of each issue, but not its text.
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "texts.segment")).scalar_one()
    after = {"page_from": 2, "page_to": 3, "area": AREA, "refs": ["T 1.3"]}
    after["issues"] = [{"line": 1, "code": "check_text"}]
    assert entry.after_hash == hashlib.sha256(canonical_json(after).encode()).hexdigest()


def test_a_verse_that_the_end_cuts_gives_check_text(db):
    result = Book(db, *CUT).segment(1, 2)
    assert [p.ref for p in result.passages] == ["T 1.1", "T 1.2"]
    assert [(i.line, i.code, i.text) for i in result.issues] == [
        (4, "no_reference", "च ।"),
        (4, "check_text", "च ।"),
    ]


def test_the_end_of_the_file_does_not_cut_a_verse(db):
    book = Book(db, "अ ॥ १.१ ॥", "क ॥ १.२ ॥\nइति")
    assert _codes(book.segment(2, 2)) == ["no_reference"]


@pytest.mark.parametrize(
    "before, issues",
    [
        (["अ ॥ १.१ ॥"], []),
        (["अ ॥ १.१ ॥\n१२"], []),
        # The page before is blank. So the page before it gives the answer.
        (["अ ॥ १.१ ॥", "", "१२"], []),
        (["अ ॥ १.१ ॥\nब", ""], ["check_text"]),
        ([""], []),
        (["अ ॥ १.१ ॥\nब\n॥ १२ ॥"], ["check_text"]),
        # Nobody approved the page before. So nobody knows where the verse starts.
        (["अ ॥ १.१ ॥", None], ["check_text"]),
    ],
)
def test_the_page_before_tells_if_the_first_verse_is_complete(db, before, issues):
    book = Book(db, *before, "क ॥ १.२ ॥\nख ॥ १.३ ॥")
    last = len(book.pages)
    assert _codes(book.segment(last, last)) == issues


def test_a_page_number_in_marks_does_not_hide_a_cut_verse(db):
    """Only a correct marker ends a verse."""
    book = Book(db, "अ ॥ १.१ ॥\nक ।", "॥ १२ ॥\nख ॥ १.२ ॥\nग ॥ १.३ ॥")
    result = book.segment(2, 2)
    assert [(i.code, i.text) for i in result.issues] == [
        ("bad_reference", "॥ १२ ॥"),
        ("check_text", "ख"),
    ]


def test_a_bad_range_is_refused(db, client, dev):
    book = Book(db, "अ ॥ १.१ ॥", "क ॥ १.२ ॥")
    _error(_post(client, dev, book.file_id, 2, 1, ["T 1.1"]), 422, "invalid_range")
    missing = _post(client, dev, book.file_id, 2, 3, ["T 1.2"])
    _error(missing, 404, "page_not_found")
    assert missing.json()["page_number"] == 3
    for page in (0, 10**12):
        _error(_post(client, dev, book.file_id, page, page, ["T 1.1"]), 422, "invalid_request")
    too_large = _post(client, dev, book.file_id, 1, MAX_SEGMENT_PAGES + 1, ["T 1.1"])
    _error(too_large, 422, "range_too_large")
    _error(_post(client, dev, book.file_id, 1, MAX_SEGMENT_PAGES, ["T 1.1"]), 404, "page_not_found")
    _nothing_imported(db)


def test_an_unknown_ref_imports_nothing(db, client, dev):
    book = Book(db, "अ ॥ १.१ ॥")
    response = _post(client, dev, book.file_id, 1, 1, ["T 1.1", "T 9.9"])
    _error(response, 422, "unknown_ref")
    assert response.json()["ref"] == "T 9.9"
    _nothing_imported(db)


def test_a_second_import_of_a_ref_is_refused(db, client, dev):
    book = Book(db, "अ ॥ १.१ ॥\nक ॥ १.२ ॥")
    # A ref that is in the request two times is imported one time.
    response = _post(client, dev, book.file_id, 1, 1, ["T 1.1", "T 1.1"])
    assert response.json()["passages"] == 1
    _error(_post(client, dev, book.file_id, 1, 1, ["T 1.2", "T 1.1"]), 409, "ref_exists")
    assert book.links("T 1.2") == []


def test_passages_roles_and_csrf(db, client):
    book = Book(db, "अ ॥ १.१ ॥")
    args = (book.file_id, 1, 1, ["T 1.1"])
    assert _post(client, {}, *args).status_code == 401
    for role in ("reviewer", "expert"):
        headers = login_as(client, make_user(db, role, totp=True))
        assert _post(client, headers, *args).status_code == 403
    headers = login_as(client, make_user(db, "superadmin", totp=True))
    _error(_post(client, {}, *args), 403, "csrf")
    _error(_post(client, headers, uuid.uuid4(), *args[1:]), 404, "not_found")
    _error(_post(client, headers, *args, area="nothing"), 422, "invalid_request")
    _error(_post(client, headers, *args[:3], []), 422, "invalid_request")
    _nothing_imported(db)
    assert _post(client, headers, *args).status_code == 200
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "texts.segment")).scalar_one()
    assert entry.actor_role == "superadmin"


def test_a_new_passage_version_keeps_the_page_links(db, client, dev):
    book = Book(db, "अ", "क ॥ १.१ ॥")
    _post(client, dev, book.file_id, 1, 2, ["T 1.1"])
    passage = db.execute(select(Passage)).scalar_one()
    before = db.execute(select(PassagePage.page_id).order_by(PassagePage.position)).all()
    edit_passage(db, passage.item_id, ["ख"], book.reviewer, "reviewer")
    passage.status = "replaced"
    db.flush()
    links = select(PassagePage.page_id).where(PassagePage.passage_item_id == passage.item_id)
    assert db.execute(links.order_by(PassagePage.position)).all() == before
    assert len(before) == 2


def test_segment_of_an_unknown_file(db):
    with pytest.raises(AppError) as error:
        segment_pages(db, uuid.uuid4(), 1, 1)
    assert (error.value.status, error.value.code) == (404, "not_found")
