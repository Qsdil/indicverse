"""The server changes of Task 12, for the review page and the page text editor."""

from sqlalchemy import select

from app.modules.audit.models import AuditEntry
from app.modules.intake.models import Page
from app.modules.jobs.service import enqueue
from app.modules.register.models import SourceFile
from app.modules.review import service as review
from app.modules.review.models import ReviewItem
from tests.conftest import login_as, make_user
from tests.texts.test_segment import AREA, Book, _post


def _item(db, version) -> ReviewItem:
    return db.execute(
        select(ReviewItem).where(
            ReviewItem.item_id == version.item_id, ReviewItem.version == version.version
        )
    ).scalar_one()


def _decide(db, version, actor, decision):
    return review.decide(db, _item(db, version).id, actor, decision, None)


def _replacements(db):
    query = select(AuditEntry).where(AuditEntry.action == "review.replace")
    return list(db.execute(query).scalars())


def test_a_new_version_keeps_the_expert_risk_after_a_rejection(db):
    book = Book(db, None)
    first = book.save(1, "अ")
    _decide(db, first, book.reviewer, "ask_expert")
    _decide(db, first, book.reviewer, "reject")
    second = book.save(1, "क", base_version=1)
    assert (_item(db, second).risk, _item(db, second).required_approvals) == ("high", 2)
    # A second rejection, with no new request, does not remove the request.
    _decide(db, second, book.reviewer, "reject")
    third = book.save(1, "ख", base_version=2)
    assert _item(db, third).risk == "high"


def test_an_approval_ends_the_expert_risk(db):
    book = Book(db, None)
    expert = make_user(db, "expert", area=AREA, totp=True)
    first = book.save(1, "अ")
    _decide(db, first, book.reviewer, "ask_expert")
    _decide(db, first, book.reviewer, "approve")
    _decide(db, first, expert, "approve")
    second = book.save(1, "क", base_version=1)
    assert _item(db, second).risk == "normal"


def test_a_replaced_draft_writes_an_audit_row_for_its_review_item(db):
    book = Book(db, None)
    first = book.save(1, "अ")
    assert _replacements(db) == []
    book.save(1, "क", base_version=1)
    [entry] = _replacements(db)
    assert (entry.target_type, entry.target_id) == ("review_item", str(_item(db, first).id))
    assert entry.actor_id == book.author.id


def test_a_closed_item_gets_no_replacement_row(db):
    book = Book(db, "अ")
    book.save(1, "क", base_version=1)
    assert _replacements(db) == []


def test_the_list_has_a_filter_by_type_and_pages(db, client, monkeypatch):
    book = Book(db, "अ ॥ १.१ ॥", "क ॥ १.२ ॥", "ग ॥ १.३ ॥")
    dev = login_as(client, book.author)
    assert _post(client, dev, book.file_id, 1, 1, ["T 1.1"]).status_code == 200

    def listed(query=""):
        response = client.get(f"/api/v1/review?{query}")
        assert response.status_code == 200, response.text
        return response.json()

    assert [row["item_type"] for row in listed("item_type=passage")] == ["passage"]
    assert [row["item_type"] for row in listed("item_type=page_text")] == ["page_text"] * 3
    monkeypatch.setattr(review, "LIST_LIMIT", 2)
    first, rest = listed("item_type=page_text"), listed("item_type=page_text&offset=2")
    assert (len(first), len(rest)) == (2, 1)
    assert not {row["id"] for row in first} & {row["id"] for row in rest}
    assert client.get("/api/v1/review?item_type=user").status_code == 422
    assert client.get("/api/v1/review?offset=-1").status_code == 422


def test_the_counts_give_the_number_for_each_status_and_type(db, client):
    book = Book(db, "अ ॥ १.१ ॥", None)
    dev = login_as(client, book.author)
    _post(client, dev, book.file_id, 1, 1, ["T 1.1"])
    book.save(2, "क")
    counts = client.get("/api/v1/review/counts").json()
    assert counts == {"approved": {"page_text": 1}, "open": {"page_text": 1, "passage": 1}}


def test_the_counts_need_a_staff_role(db, client):
    login_as(client, make_user(db, "reader"))
    assert client.get("/api/v1/review/counts").status_code == 403


def test_the_issue_codes_of_an_import_are_in_the_review_item(db, client):
    """Ruling P48. The reviewer must see that a verse can be cut."""
    book = Book(db, "अ", "क ॥ १.१ ॥\nख ॥ १.२ ॥\nग ॥ १.२ ॥")
    dev = login_as(client, book.author)
    response = _post(client, dev, book.file_id, 2, 2, ["T 1.1", "T 1.2"])
    assert response.status_code == 200, response.text
    items = client.get("/api/v1/review?item_type=passage").json()
    issues = {row["text"]["ref"]: row["issues"] for row in items}
    assert issues == {"T 1.1": ["check_text"], "T 1.2": ["duplicate_ref"]}
    pages = client.get("/api/v1/review?item_type=page_text").json()
    assert [row["issues"] for row in pages] == [[], []]


def test_the_file_list_shows_that_ocr_jobs_wait_or_run(db, client):
    book = Book(db, None)
    page = db.get_one(Page, book.pages[0].id)
    login_as(client, book.author)
    query = f"/api/v1/files?edition={db.get_one(SourceFile, book.file_id).edition_id}"
    assert client.get(query).json()[0]["ocr_active"] is False
    job = enqueue(db, "ocr_page", {"page_id": str(page.id)})
    assert client.get(query).json()[0]["ocr_active"] is True
    job.status = "running"
    db.flush()
    assert client.get(query).json()[0]["ocr_active"] is True
    job.status = "done"
    db.flush()
    assert client.get(query).json()[0]["ocr_active"] is False


def test_the_page_route_gives_the_data_of_the_editor(db, client):
    book = Book(db, None)
    page = db.get_one(Page, book.pages[0].id)
    page.text_layer = "अ\nक"
    db.flush()
    login_as(client, book.reviewer)
    response = client.get(f"/api/v1/pages/{page.id}")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "id": str(page.id),
        "number": 1,
        "file_name": "book.pdf",
        "text_layer": "अ\nक",
        "has_clean_image": False,
    }
    assert client.get(f"/api/v1/pages/{book.file_id}").status_code == 404


def test_the_page_route_needs_a_staff_role(db, client):
    book = Book(db, None)
    login_as(client, make_user(db, "reader"))
    assert client.get(f"/api/v1/pages/{book.pages[0].id}").status_code == 403
