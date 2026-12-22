"""The page images that the public can see. The route is a security boundary."""

import uuid

import pytest
from sqlalchemy import event, select, text

from app.config import get_settings
from app.modules.intake.models import Page
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.releases import signing
from app.modules.releases.models import Release
from app.modules.releases.service import create_release, public_passages, verify_all_releases
from app.modules.review.models import ReviewItem
from app.modules.review.service import decide
from app.modules.texts import reading
from app.modules.texts.importer import import_texts
from app.modules.texts.models import Passage, PassagePage, Translation
from app.modules.texts.service import edit_passage
from tests.conftest import make_user

AREA = "gita_yoga"
URL = "/api/v1/public/page-images/"
IMAGE = b"\x89PNG original"
CLEAN = b"\x89PNG clean"
REFUSED = {"error": {"code": "not_found", "message": "The page image does not exist."}}


class Book:
    """A file with one page for each number, and an approved passage on the first page."""

    def __init__(self, db, storage):
        self.db, self.storage = db, storage
        self.author = make_user(db, "developer", totp=True)
        self.reviewer = make_user(db, "reviewer", area=AREA, totp=True)
        self.releaser = make_user(db, "superadmin", totp=True)
        source = Source(code="T", title_en="T", period="ancient", area=AREA)
        db.add(source)
        db.flush()
        self.source_id = source.id
        self.edition = self.add_edition("T-1")
        self.file = self.add_file()
        self.page = self.add_page(1)
        self.passage = self.add_passage(1)
        self.link(self.passage, self.page)

    def add_edition(self, code):
        edition = Edition(source_id=self.source_id, code=code, title=code, show_page_images=True)
        self.db.add(edition)
        self.db.flush()
        return edition

    def add_file(self):
        file = SourceFile(
            edition_id=self.edition.id,
            file_name="a.pdf",
            sha256=uuid.uuid4().hex * 2,
            mime="application/pdf",
            size=1,
            storage_path="aa/a",
        )
        self.db.add(file)
        self.db.flush()
        return file

    def add_page(self, number):
        image, clean = f"pages/{number}.png", f"pages/{number}.clean.png"
        (self.storage / "pages").mkdir(exist_ok=True)
        (self.storage / image).write_bytes(IMAGE)
        (self.storage / clean).write_bytes(CLEAN)
        page = Page(
            file_id=self.file.id,
            number=number,
            image_path=image,
            clean_image_path=clean,
            width=1,
            height=1,
            text_source="ocr",
        )
        self.db.add(page)
        self.db.flush()
        return page

    def add_passage(self, verse):
        ref = f"T 1.{verse}"
        row = {"ref": ref, "chapter": 1, "verse": verse, "padas": ["कर्मण्येवाधिकारस्ते ॥"]}
        data = {"edition_code": "T-1", "area": AREA, "passages": [row]}
        import_texts(self.db, data, self.author, "developer")
        passage = self.db.execute(select(Passage).where(Passage.ref == ref)).scalar_one()
        self.approve(passage)
        return passage

    def approve(self, passage):
        item = self.db.execute(
            select(ReviewItem).where(
                ReviewItem.item_id == passage.item_id, ReviewItem.version == passage.version
            )
        ).scalar_one()
        decide(self.db, item.id, self.reviewer, "approve", None)

    def link(self, passage, *pages):
        for position, page in enumerate(pages, start=1):
            self.db.add(
                PassagePage(passage_item_id=passage.item_id, page_id=page.id, position=position)
            )
        self.db.flush()

    def release(self, *passages):
        refs = [("passage", row.item_id, row.version) for row in passages or [self.passage]]
        return create_release(self.db, refs, self.releaser, None)

    def run(self, statement, **values):
        """Change the database directly, as a person with the password of the database can."""
        self.db.flush()
        self.db.execute(text(statement), values)
        self.db.expire_all()


@pytest.fixture
def storage(tmp_path, monkeypatch):
    folder = tmp_path / "files"
    folder.mkdir()
    monkeypatch.setattr(get_settings(), "storage_dir", str(folder))
    return folder


@pytest.fixture
def book(db, storage):
    return Book(db, storage)


def _urls(db, *passages):
    found = reading.page_image_urls(db, [passage.item_id for passage in passages])
    return {item_id: [url for url, _ in pages] for item_id, pages in found.items()}


def _is_public(client, db, book, page=None, passage=None) -> bool:
    """Ask the route and the URL function. The two must always agree."""
    page, passage = page or book.page, passage or book.passage
    response = client.get(f"{URL}{page.id}")
    urls = _urls(db, passage)[passage.item_id]
    if response.status_code == 200:
        assert response.content == IMAGE
        assert f"{URL}{page.id}" in urls
        return True
    assert (response.status_code, response.json()) == (404, REFUSED)
    assert f"{URL}{page.id}" not in urls
    return False


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("released", [True, False])
def test_public_image_needs_flag_and_release(client, db, book, flag, released):
    book.edition.show_page_images = flag
    if released:
        book.release()
    db.flush()
    assert _is_public(client, db, book) is (flag and released)


def test_the_image_is_the_original_and_no_cache_keeps_it(client, book):
    book.release()
    for query in ("", "?variant=clean"):
        response = client.get(f"{URL}{book.page.id}{query}")
        assert (response.status_code, response.content) == (200, IMAGE)
        assert response.headers["content-type"] == "image/png"
        assert response.headers["cache-control"] == "no-store"


CHANGES = {
    "signature": "UPDATE releases SET signature = 'x'",
    "manifest": "UPDATE releases SET manifest = jsonb_set(manifest, '{note}', '\"x\"')",
    "hash": "UPDATE releases SET manifest_sha256 = 'x'",
    "date": "UPDATE releases SET at = at + interval '1 day'",
    "withdrawn": "UPDATE releases SET valid = false",
    "superseded": "UPDATE passages SET status = 'replaced'",
    "text": "UPDATE passages SET padas = '[\"x\"]'",
    "version": "UPDATE passages SET version = 2",
    "no link": "DELETE FROM passage_pages",
    "no flag": "UPDATE editions SET show_page_images = false",
}


@pytest.mark.parametrize("statement", CHANGES.values(), ids=CHANGES)
def test_a_change_after_the_release_hides_the_image(client, db, book, statement):
    """The check runs for each request. It does not wait for the next start of the program."""
    book.release()
    assert _is_public(client, db, book)
    book.run(statement)
    assert not _is_public(client, db, book)


def test_a_passage_that_is_not_in_the_manifest_shows_no_image(client, db, book):
    release = book.release()
    page, passage = book.add_page(2), book.add_passage(2)
    book.link(passage, page)
    book.run(
        "UPDATE passages SET status = 'released', release_id = :release WHERE id = :id",
        release=release.id,
        id=passage.id,
    )
    assert not _is_public(client, db, book, page, passage)
    assert _is_public(client, db, book)


def test_a_page_of_a_different_edition_is_refused(client, db, book):
    """The flag of the edition of the passage does not permit the pages of other editions."""
    book.release()
    book.file.edition_id = book.add_edition("T-2").id
    db.flush()
    assert not _is_public(client, db, book)


def test_a_page_with_no_public_passage_is_refused(client, db, book):
    """A public passage opens only its own pages."""
    book.release()
    page, passage = book.add_page(2), book.add_passage(2)
    assert not _is_public(client, db, book, page)
    book.link(passage, page)
    assert not _is_public(client, db, book, page, passage)


@pytest.mark.parametrize("page_id", ["5d4c873c-953a-4a1c-92df-22c8225881f3", "x", "1", "a%00b"])
def test_an_unknown_id_is_refused(client, book, page_id):
    book.release()
    response = client.get(f"{URL}{page_id}")
    assert (response.status_code, response.json()) == (404, REFUSED)


@pytest.mark.parametrize("place", ["absolute", "parent", "link", "folder", "missing"])
def test_only_a_file_in_the_storage_folder_is_sent(client, db, book, storage, place):
    book.release()
    secret = storage.parent / "secret.png"
    secret.write_bytes(IMAGE)
    (storage / "link.png").symlink_to(secret)
    book.page.image_path = {
        "absolute": str(secret),
        "parent": "../secret.png",
        "link": "link.png",
        "folder": "pages",
        "missing": "pages/9.png",
    }[place]
    db.flush()
    assert not _is_public(client, db, book)


def test_one_public_passage_is_sufficient(client, db, book):
    """A page has some verses. One of them can be a draft, or can have a damaged release."""
    second = book.add_passage(2)
    book.link(second, book.page)
    damaged = book.release()
    assert _is_public(client, db, book)
    book.release(second)
    book.run("UPDATE releases SET signature = 'x' WHERE id = :id", id=damaged.id)
    assert _is_public(client, db, book, passage=second)
    assert _urls(db, book.passage) == {book.passage.item_id: []}


def test_a_new_version_keeps_the_image(client, db, book):
    book.release()
    new = edit_passage(db, book.passage.item_id, ["नव पाद ॥"], book.author, "superadmin")
    assert _is_public(client, db, book)
    book.approve(new)
    book.release(new)
    db.refresh(book.passage)
    assert book.passage.status == "replaced"
    assert _is_public(client, db, book)


@pytest.mark.usefixtures("fixed_window")
def test_the_route_has_the_public_rate_limit(client, book):
    book.release()
    answers = [client.get(f"{URL}{book.page.id}") for _ in range(31)]
    assert [answer.status_code for answer in answers] == [200] * 30 + [429]
    assert answers[-1].json()["error"]["code"] == "rate_limited"
    assert int(answers[-1].headers["retry-after"]) >= 1


def test_the_urls_have_the_order_of_the_text(db, book):
    pages, passage = [book.add_page(number) for number in (2, 3)], book.add_passage(2)
    book.link(passage, *reversed(pages))
    book.release(book.passage, passage)
    draft, unknown = book.add_passage(3), uuid.uuid4()
    items = [book.passage.item_id, passage.item_id, draft.item_id, unknown]
    assert reading.page_image_urls(db, items) == {
        book.passage.item_id: [(f"{URL}{book.page.id}", 1)],
        passage.item_id: [(f"{URL}{pages[1].id}", 3), (f"{URL}{pages[0].id}", 2)],
        draft.item_id: [],
        unknown: [],
    }
    assert reading.page_image_urls(db, []) == {}


def test_the_number_of_queries_for_urls_does_not_change(db, book):
    passages = [book.passage] + [book.add_passage(verse) for verse in (2, 3, 4)]
    for passage in passages[1:]:
        book.link(passage, book.page)
    for passage in passages:
        book.release(passage)
    count = 0

    def add(*arguments):
        nonlocal count
        count += 1

    connection, counts = db.connection(), []
    event.listen(connection, "before_cursor_execute", add)
    try:
        for part in (passages[:1], passages):
            items = [passage.item_id for passage in part]
            # The objects of the session must not hide a query.
            db.expire_all()
            count = 0
            assert all(reading.page_image_urls(db, items).values())
            counts.append(count)
    finally:
        event.remove(connection, "before_cursor_execute", add)
    assert counts == [2, 2]


# Each change keeps the date, the releaser, and the note. So only the form of the items is wrong.
BAD_ITEMS = {
    "no items": lambda item: None,
    "items not a list": lambda item: 1,
    "item not a dict": lambda item: ["x"],
    "no type": lambda item: [{key: item[key] for key in item if key != "type"}],
    "no item id": lambda item: [{key: item[key] for key in item if key != "item_id"}],
    "item id not a text": lambda item: [{**item, "item_id": [item["item_id"]]}],
    "version not a number": lambda item: [{**item, "version": {}}],
    "no hash": lambda item: [{key: item[key] for key in item if key != "content_sha256"}],
    "pages not a list": lambda item: [{**item, "pages": 1}],
    "page link not a dict": lambda item: [{**item, "pages": ["x"]}],
    "page id not a text": lambda item: [{**item, "pages": [{"page_id": [], "position": 1}]}],
    "position not a number": lambda item: [{**item, "pages": [{"page_id": "x", "position": "1"}]}],
}


@pytest.mark.parametrize("change", BAD_ITEMS.values(), ids=BAD_ITEMS)
def test_a_signed_manifest_with_an_incorrect_form_is_refused(client, db, book, change):
    """Only a person with the signing key can make such a manifest. It gives no 500 answer."""
    release_id = book.release().id
    release = db.get(Release, release_id)
    items = change(release.manifest["items"][0])
    manifest = {key: value for key, value in release.manifest.items() if key != "items"}
    if items is not None:
        manifest["items"] = items
    release.manifest = manifest
    release.manifest_sha256 = signing.manifest_sha256(manifest)
    release.signature = signing.sign(manifest)
    db.flush()
    assert not _is_public(client, db, book)
    assert verify_all_releases(db) == [release_id]


def test_the_urls_do_not_read_the_embeddings(db, book):
    """An embedding has 1024 numbers, and the check of the manifest does not use it."""
    book.release()
    db.expire_all()
    statements = []

    def note(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        assert reading.page_image_urls(db, [book.passage.item_id])
    finally:
        event.remove(connection, "before_cursor_execute", note)
    assert statements
    assert not [statement for statement in statements if "embedding" in statement]


def _sign_again(db, release, change_item):
    """Change each item of the manifest and sign it, as the program did or could do."""
    manifest = {**release.manifest, "items": [change_item(i) for i in release.manifest["items"]]}
    release.manifest = manifest
    release.manifest_sha256 = signing.manifest_sha256(manifest)
    release.signature = signing.sign(manifest)
    db.flush()


def test_the_manifest_signs_the_page_links_of_each_passage(db, book):
    second = book.add_page(2)
    db.add(PassagePage(passage_item_id=book.passage.item_id, page_id=second.id, position=2))
    bare = book.add_passage(2)
    data = {"edition_code": "T-1", "area": AREA}
    data["translations"] = [{"ref": "T 1.1", "language": "en", "translator": "X", "text": "A."}]
    import_texts(db, data, book.author, "developer")
    translation = db.execute(select(Translation)).scalar_one()
    book.approve(translation)
    refs = [("passage", row.item_id, row.version) for row in (book.passage, bare)]
    refs.append(("translation", translation.item_id, translation.version))
    release = create_release(db, refs, book.releaser, None)
    pages = {item["item_id"]: item.get("pages") for item in release.manifest["items"]}
    assert pages == {
        str(book.passage.item_id): [
            {"page_id": str(book.page.id), "position": 1},
            {"page_id": str(second.id), "position": 2},
        ],
        str(bare.item_id): [],
        str(translation.item_id): None,
    }


def test_a_link_that_is_added_after_the_release_shows_no_image(client, db, book):
    book.release()
    page = book.add_page(2)
    book.run(
        "INSERT INTO passage_pages (passage_item_id, page_id, position) VALUES (:item, :page, 2)",
        item=book.passage.item_id,
        page=page.id,
    )
    assert not _is_public(client, db, book, page)
    assert _is_public(client, db, book)
    assert verify_all_releases(db) == []


@pytest.mark.parametrize("change", ["page_id = :page", "position = 2"])
def test_a_changed_link_shows_no_image(client, db, book, change):
    book.release()
    page = book.add_page(2)
    book.run(
        f"UPDATE passage_pages SET {change}", **({"page": page.id} if "page" in change else {})
    )
    assert not _is_public(client, db, book, page)
    assert not _is_public(client, db, book)


def test_a_release_from_before_the_page_links_has_no_public_image(client, db, book):
    """Its texts stay public. A new release of the passage makes the images public."""
    release = book.release()
    _sign_again(db, release, lambda item: {k: v for k, v in item.items() if k != "pages"})
    assert not _is_public(client, db, book)
    assert verify_all_releases(db) == []
    assert db.execute(public_passages(db)).scalars().all() == [book.passage]
    new = edit_passage(db, book.passage.item_id, ["नव पाद ॥"], book.author, "superadmin")
    book.approve(new)
    book.release(new)
    assert _is_public(client, db, book)
