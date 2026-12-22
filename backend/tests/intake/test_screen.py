"""The server parts of the intake screen."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select

from app.modules.intake import service
from app.modules.intake.models import Page
from app.modules.jobs.models import Job
from app.modules.jobs.service import enqueue, run_one
from app.modules.ocr.service import start_ocr
from app.modules.review.models import ReviewItem
from app.modules.texts.models import Passage
from app.worker import HANDLERS
from tests.conftest import login_as, make_user
from tests.intake.files import make_pdf

# A verse of 9 padas, and a verse with a pada of 501 characters. Each one is over an import limit.
MANY_PADAS = "अ ।\n" * 8 + "अ ॥ १.१ ॥\n"
LONG_PADA = "अ" * 501 + " ॥ १.२ ॥\n"
GOOD = "अ" * 500 + " ॥ १.३ ॥\n"


def _work(db):
    handlers = HANDLERS | {"ocr_page": lambda session, payload: None}
    while run_one(db, handlers) is not None:
        pass


def _later(db, job):
    """Give the job a start time in the future, as after a failed attempt."""
    job.run_after = func.now() + timedelta(hours=1)
    db.flush()


def _due(db, job) -> bool:
    query = select(Job.run_after <= func.now()).where(Job.id == job.id)
    return db.execute(query).scalar_one()


def _queued(db, type):
    query = select(Job).where(Job.type == type, Job.status == "queued")
    return list(db.execute(query).scalars())


def test_the_preview_shows_the_passages_over_an_import_limit(db, client, add):
    file = add((MANY_PADAS + LONG_PADA + GOOD).encode(), "text/plain")
    _work(db)
    login_as(client, make_user(db, "reviewer", totp=True))
    body = client.get(f"/api/v1/files/{file.id}/parse").json()
    assert [p["ref"] for p in body["passages"]] == ["T 1.1", "T 1.2", "T 1.3"]
    assert [(i["code"], i["text"], i["line"]) for i in body["issues"]] == [
        ("over_limit", "T 1.1", 9),
        ("over_limit", "T 1.2", 10),
    ]


def test_the_import_error_names_the_ref_that_is_over_a_limit(db, client, add):
    file = add((GOOD + LONG_PADA).encode(), "text/plain")
    _work(db)
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"area": "gita_yoga", "refs": ["T 1.3", "T 1.2"]}
    response = client.post(f"/api/v1/files/{file.id}/import-parsed", json=body, headers=headers)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "over_limit"
    assert "T 1.2" in response.json()["error"]["message"]
    assert response.json()["ref"] == "T 1.2"
    assert db.execute(select(Passage)).all() == []


def test_the_preview_of_a_page_range(db, client, add, monkeypatch):
    """Ruling P44. The preview reads the approved text, as the import of the range does."""
    file = add(make_pdf(None, None))
    _work(db)
    pages = db.execute(select(Page).where(Page.file_id == file.id).order_by(Page.number)).scalars()
    texts = {page.id: text for page, text in zip(pages, ["अ ॥ १.१ ॥", MANY_PADAS], strict=True)}

    class Version:
        def __init__(self, text):
            self.text = text

    monkeypatch.setattr(
        "app.modules.texts.segment.approved_text", lambda session, page_id: Version(texts[page_id])
    )
    url = f"/api/v1/files/{file.id}/passages"
    query = {"page_from": 1, "page_to": 2}
    assert client.get(url, params=query).status_code == 401
    login_as(client, make_user(db, "reader"))
    assert client.get(url, params=query).status_code == 403
    login_as(client, make_user(db, "reviewer", totp=True))
    response = client.get(url, params=query)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(p["ref"], p["page_number"]) for p in body["passages"]] == [("T 1.1", 1)]
    assert [i["code"] for i in body["issues"]] == ["duplicate_ref"]
    assert db.execute(select(Passage)).all() == []


def test_the_errors_of_a_page_range_preview(db, client, add):
    file = add(make_pdf(None))
    _work(db)
    login_as(client, make_user(db, "reviewer", totp=True))
    url = f"/api/v1/files/{file.id}/passages"
    for params, status, code in (
        ({"page_from": 2, "page_to": 1}, 422, "invalid_range"),
        ({"page_from": 1, "page_to": 101}, 422, "range_too_large"),
        ({"page_from": 2, "page_to": 2}, 404, "page_not_found"),
        ({"page_from": 1, "page_to": 1}, 409, "page_not_approved"),
    ):
        response = client.get(url, params=params)
        assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert client.get(url, params={"page_from": 0, "page_to": 1}).status_code == 422
    unknown = f"/api/v1/files/{uuid.uuid4()}/passages"
    assert client.get(unknown, params={"page_from": 1, "page_to": 1}).status_code == 404


def test_run_again_adds_no_second_job(db, client, add):
    file = add(make_pdf("alpha"))
    (job,) = _queued(db, "intake_file")
    _later(db, job)
    headers = login_as(client, make_user(db, "developer", totp=True))
    response = client.post(f"/api/v1/files/{file.id}/intake", headers=headers)
    assert (response.status_code, response.json()["intake_status"]) == (202, "queued")
    assert _queued(db, "intake_file") == [job]
    # "Run again" has an immediate effect.
    assert _due(db, job)


def test_run_again_keeps_the_status_of_a_running_file(db, add):
    file = add(make_pdf("alpha"))
    file.intake_status = "running"
    db.flush()
    (job,) = _queued(db, "intake_file")
    assert service.start_intake(db, file).id == job.id
    assert file.intake_status == "running"


def test_run_the_ocr_again_starts_a_waiting_job_now(db, add):
    file = add(make_pdf(None))
    _work(db)
    page = db.execute(select(Page).where(Page.file_id == file.id)).scalar_one()
    job = db.execute(select(Job).where(Job.type == "ocr_page")).scalar_one()
    job.status = "queued"
    _later(db, job)
    assert not _due(db, job)
    assert start_ocr(db, page.id).id == job.id
    assert _due(db, job)


def test_the_file_list_shows_the_pages_with_a_failed_ocr(db, client, add):
    file = add(make_pdf(None, None, None, None))
    other = add(make_pdf(None))
    _work(db)
    pages = list(
        db.execute(select(Page).where(Page.file_id == file.id).order_by(Page.number)).scalars()
    )
    jobs = {page.number: enqueue(db, "ocr_page", {"page_id": str(page.id)}) for page in pages}
    # Page 1 failed. Page 2 waits after a failure. Page 3 waits for its first attempt. The last
    # job of page 4 is done, so an earlier failure does not count.
    jobs[1].status, jobs[1].error = "failed", "Too slow."
    jobs[2].error = "No language."
    jobs[4].status = "done"
    db.flush()
    login_as(client, make_user(db, "reviewer", totp=True))
    first, second = client.get(f"/api/v1/files?edition={file.edition_id}").json()
    assert first["ocr_problems"] == [
        {"page_id": str(pages[0].id), "page_number": 1, "status": "failed", "error": "Too slow."},
        {
            "page_id": str(pages[1].id),
            "page_number": 2,
            "status": "queued",
            "error": "No language.",
        },
    ]
    assert (second["id"], second["ocr_problems"]) == (str(other.id), [])


def test_the_file_import_saves_the_issue_codes(db, client, add):
    """Ruling P48. The reviewer must see that a verse can be cut."""
    file = add("क ।\n\nख ॥ १.१ ॥\nग ॥ १.२ ॥".encode(), "text/plain")
    _work(db)
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"area": "gita_yoga", "refs": ["T 1.1", "T 1.2"]}
    response = client.post(f"/api/v1/files/{file.id}/import-parsed", json=body, headers=headers)
    assert response.status_code == 200, response.text
    query = select(Passage.ref, ReviewItem.issue_codes).join(
        ReviewItem, ReviewItem.item_id == Passage.item_id
    )
    assert dict(db.execute(query).all()) == {"T 1.1": ["check_text"], "T 1.2": []}
