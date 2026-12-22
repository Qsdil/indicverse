"""The data of the side-by-side reader."""

import uuid

import pytest
from sqlalchemy import event

from app.modules.intake.models import Page
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.texts.models import Commentary, Passage, PassagePage, Translation
from tests.conftest import login_as, make_user

URL = "/api/v1/reading/T-1"
ITEM = "5d4c873c-953a-4a1c-92df-22c8225881f3"


class Shelf:
    """Two editions of one source. The methods add rows to the first edition."""

    def __init__(self, db):
        self.db = db
        source = Source(code="T", title_en="T", period="ancient", area="gita_yoga")
        db.add(source)
        db.flush()
        self.edition, self.other = (
            Edition(source_id=source.id, code=code, title=code) for code in ("T-1", "T-2")
        )
        db.add_all([self.edition, self.other])
        db.flush()

    def _add(self, row):
        self.db.add(row)
        self.db.flush()
        return row

    def passage(self, chapter, verse, status="approved", **other) -> Passage:
        values = {"edition_id": self.edition.id, "ref": f"T {chapter}.{verse}", "padas": ["क"]}
        values |= {"text_dev": "क", "iast": "ka", "key_slp1": "ka", "status": status}
        return self._add(Passage(chapter=chapter, verse=verse, **(values | other)))

    def translation(self, passage, text="t", status="approved", **other) -> Translation:
        values = {"passage_item_id": passage.item_id, "language": "en", "translator": "A"}
        values |= {"text": text, "key_norm": text, "status": status}
        return self._add(Translation(**(values | other)))

    def commentary(self, passage, text="c", status="approved", **other) -> Commentary:
        values = {"passage_item_id": passage.item_id, "language": "sa", "commentator": "A"}
        values |= {"school": "S", "text": text, "key_norm": text, "status": status}
        return self._add(Commentary(**(values | other)))

    def pages(self, count) -> list[Page]:
        file = self._add(
            SourceFile(
                edition_id=self.edition.id,
                file_name="a.pdf",
                sha256=uuid.uuid4().hex * 2,
                mime="application/pdf",
                size=1,
                storage_path="aa/a",
            )
        )
        return [
            self._add(
                Page(
                    file_id=file.id,
                    number=n,
                    image_path="x",
                    width=1,
                    height=1,
                    text_source="ocr",
                )
            )
            for n in range(1, count + 1)
        ]

    def link(self, passage, *pages):
        for position, page in enumerate(pages, start=1):
            self._add(
                PassagePage(passage_item_id=passage.item_id, page_id=page.id, position=position)
            )


@pytest.fixture
def shelf(db):
    return Shelf(db)


@pytest.fixture
def staff(db, client):
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    return client


def _read(client, **params):
    response = client.get(URL, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _numbers(answer):
    return [(item["chapter"], item["verse"]) for item in answer["items"]]


def _read_all(client, between=None, **params):
    """Read each page. Call the function `between` one time, after the first page."""
    items, key = [], None
    while True:
        answer = _read(client, **params, **({"after": key} if key else {}))
        items += answer["items"]
        key = answer["next"]
        if key is None:
            return items
        if between is not None:
            between()
            between = None


def test_reading_order_is_chapter_then_verse(shelf, staff):
    for chapter, verse in [(10, 1), (2, 10), (2, 9), (None, None), (1, 2), (2, None), (2, 100)]:
        shelf.passage(chapter, verse)
    answer = _read(staff)
    # A number that is not known comes last.
    order = [(1, 2), (2, 9), (2, 10), (2, 100), (2, None), (10, 1), (None, None)]
    assert _numbers(answer) == order
    assert answer["next"] is None
    assert [(i["chapter"], i["verse"]) for i in _read_all(staff, limit=1)] == order


def test_reading_next_page_has_no_gap(shelf, staff):
    for verse in (2, 4, 9, 10, 11):
        shelf.passage(1, verse)

    def add():
        """Add one verse before the key, one directly after it, and one at the end."""
        for verse in (3, 5, 12):
            shelf.passage(1, verse)

    items = _read_all(staff, between=add, limit=2)
    # Verse 3 is before the key. It is not in this walk, and it moves no other verse.
    assert [item["verse"] for item in items] == [2, 4, 5, 9, 10, 11, 12]


def test_two_items_with_the_same_number_are_in_two_pages(shelf, staff):
    made = {str(shelf.passage(1, 1).item_id) for _ in range(3)}
    items = [item["item_id"] for item in _read_all(staff, limit=1)]
    assert len(items) == 3
    assert set(items) == made


def test_the_last_page_has_no_key(shelf, staff):
    """A full last page must not give a key to an empty page."""
    for verse in (1, 2):
        shelf.passage(1, verse)
    assert _read(staff, limit=2)["next"] is None


def test_reading_gives_the_latest_approved_or_released_version(shelf, staff):
    def versions(verse, *states):
        item_id = uuid.uuid4()
        for version, status in enumerate(states, start=1):
            shelf.passage(1, verse, status, item_id=item_id, version=version)

    versions(1, "released", "approved", "draft")
    versions(2, "replaced", "released", "rejected")
    versions(3, "draft")
    versions(4, "replaced", "rejected")
    shown = [(i["verse"], i["version"], i["status"]) for i in _read(staff)["items"]]
    assert shown == [(1, 2, "approved"), (2, 2, "released")]


def test_reading_gives_all_the_parts_of_a_passage(shelf, staff):
    passage, other = shelf.passage(2, 47, padas=["क ख"], iast="ka kha"), shelf.passage(2, 48)
    first, second, third = shelf.pages(3)
    shelf.link(passage, second, first)
    shelf.link(other, third)
    old = shelf.translation(passage, "old", "released", translator="B")
    new = shelf.translation(passage, "new", translator="B", item_id=old.item_id, version=2)
    shelf.translation(passage, "open", "draft", translator="B", item_id=old.item_id, version=3)
    shelf.translation(passage, "a")
    shelf.translation(passage, "h", language="hi")
    shelf.translation(passage, "hidden", "draft", translator="C")
    note = shelf.commentary(passage, "note", "released")
    shelf.commentary(passage, "hidden", "rejected", commentator="B")
    shelf.commentary(other, "other")

    shown, next_verse = _read(staff)["items"]
    assert [row["text"] for row in shown["translations"]] == ["a", "new", "h"]
    assert shown["translations"][1] == {
        "item_id": str(new.item_id),
        "language": "en",
        "translator": "B",
        "text": "new",
        "status": "approved",
        "version": 2,
    }
    assert shown["commentaries"] == [
        {
            "item_id": str(note.item_id),
            "commentator": "A",
            "school": "S",
            "language": "sa",
            "text": "note",
            "status": "released",
            "version": 1,
        }
    ]
    # The pages have the order of the text, not of their numbers.
    assert shown["pages"] == [
        {"id": str(second.id), "number": 2},
        {"id": str(first.id), "number": 1},
    ]
    assert (shown["ref"], shown["padas"], shown["iast"]) == ("T 2.47", ["क ख"], "ka kha")
    assert (next_verse["translations"], len(next_verse["commentaries"])) == ([], 1)
    assert next_verse["pages"] == [{"id": str(third.id), "number": 3}]


def test_reading_one_chapter(shelf, staff):
    for chapter, verse in [(1, 1), (2, 1), (2, 2), (2, 3), (3, 1)]:
        shelf.passage(chapter, verse)
    shelf.passage(2, 9, edition_id=shelf.other.id)
    assert [(i["chapter"], i["verse"]) for i in _read_all(staff, chapter=2, limit=2)] == [
        (2, 1),
        (2, 2),
        (2, 3),
    ]
    assert _read(staff, chapter=9) == {"items": [], "next": None}


def test_reading_starts_at_a_verse_and_continues_into_the_next_chapter(shelf, staff):
    for chapter, verse in [(1, 1), (2, 1), (2, 2), (2, 3), (3, 1)]:
        shelf.passage(chapter, verse)
    expected = [(2, 2), (2, 3), (3, 1)]
    assert _numbers(_read(staff, chapter=2, verse=2)) == expected
    items = _read_all(staff, chapter=2, verse=2, limit=1)
    assert [(i["chapter"], i["verse"]) for i in items] == expected


def test_a_verse_needs_a_chapter(shelf, staff):
    response = staff.get(URL, params={"verse": 2})
    assert (response.status_code, response.json()["error"]["code"]) == (422, "invalid_verse")
    assert staff.get(URL, params={"chapter": 1, "verse": 2**31}).status_code == 422


def test_the_limit_is_20_and_at_most_50(shelf, staff):
    for verse in range(1, 52):
        shelf.passage(1, verse)
    assert len(_read(staff)["items"]) == 20
    assert len(_read(staff, limit=50)["items"]) == 50
    for limit in (0, 51):
        assert staff.get(URL, params={"limit": limit}).status_code == 422


def test_the_number_of_queries_does_not_change(db, shelf, staff):
    page = shelf.pages(1)[0]
    for verse in range(1, 11):
        passage = shelf.passage(1, verse)
        shelf.translation(passage)
        shelf.commentary(passage)
        shelf.link(passage, page)
    statements = []

    def add(connection, cursor, statement, *other):
        statements.append(statement)

    connection, counts = db.connection(), []
    event.listen(connection, "before_cursor_execute", add)
    try:
        for limit in (1, 10):
            statements.clear()
            assert len(_read(staff, limit=limit)["items"]) == limit
            counts.append(len([s for s in statements if s.startswith("SELECT")]))
    finally:
        event.remove(connection, "before_cursor_execute", add)
    assert counts[0] == counts[1]


@pytest.mark.parametrize(
    "key",
    [
        "",
        "2",
        "1.2",
        "1.2.x",
        f"1.x.{ITEM}",
        f"99999999999.1.{ITEM}",
        f"१.२.{ITEM}",
        f"1.2.{ITEM}\n",
        "1.2.\x00",
    ],
)
def test_a_key_with_an_incorrect_form_is_refused(shelf, staff, key):
    response = staff.get(URL, params={"after": key})
    assert (response.status_code, response.json()["error"]["code"]) == (422, "invalid_after")


def test_an_unknown_edition_or_a_large_number_is_refused(shelf, staff):
    for code in ("NONE", "T%00"):
        response = staff.get(f"/api/v1/reading/{code}")
        assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")
    assert staff.get(URL, params={"chapter": 2**31}).status_code == 422


def test_reading_is_for_staff(db, client, shelf):
    assert client.get(URL).status_code == 401
    login_as(client, make_user(db, "reader"))
    assert client.get(URL).status_code == 403
