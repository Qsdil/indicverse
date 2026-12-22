import uuid

import pytest
from sqlalchemy import String, cast, select
from sqlalchemy.exc import IntegrityError

from app.modules.audit.models import AuditEntry
from app.modules.intake import detect, render, service
from app.modules.intake.models import Page
from app.modules.jobs.models import Job
from app.modules.jobs.service import MAX_ATTEMPTS, run_one
from app.worker import HANDLERS
from tests.conftest import BACKEND_DIR, login_as, make_user
from tests.intake.files import TEXT, make_image, make_pdf, make_tiff


def _work(db):
    """Run all the due jobs. Return the intake jobs. The OCR has its own tests."""
    handlers = HANDLERS | {"ocr_page": lambda session, payload: None}
    jobs = []
    while (job := run_one(db, handlers)) is not None:
        jobs.append(job)
    return [job for job in jobs if job.type == "intake_file"]


def _change_text(monkeypatch, change):
    """Change the text layer that the child process finds."""
    read = render.in_child

    def changed(task, *arguments):
        answer = read(task, *arguments)
        return answer | {"text": change(answer["text"])} if task == "page" else answer

    monkeypatch.setattr(render, "in_child", changed)


def _pages(db, file):
    query = select(Page).where(Page.file_id == file.id).order_by(Page.number)
    return list(db.execute(query).scalars())


def test_an_upload_queues_the_intake(db, add):
    file = add(make_pdf(TEXT))
    job = db.execute(select(Job)).scalar_one()
    assert (job.type, job.payload) == ("intake_file", {"file_id": str(file.id)})
    assert (file.intake_status, file.intake_error, file.kind) == ("queued", None, None)


def test_pdf_with_text_layer_makes_pages(db, add, storage):
    file = add(make_pdf(TEXT, TEXT + " Two"))
    assert [job.status for job in _work(db)] == ["done"]
    assert (file.intake_status, file.kind, file.page_count) == ("done", "pdf_text", 2)
    pages = _pages(db, file)
    assert [page.number for page in pages] == [1, 2]
    assert [page.text_layer.strip() for page in pages] == [TEXT, TEXT + " Two"]
    for page in pages:
        assert page.text_source == "text_layer"
        assert (page.width, page.height) == (834, 834)
        assert page.image_path == f"pages/{file.id}/{page.number}.png"
        assert page.clean_image_path is None
        image = storage / page.image_path
        assert image.read_bytes().startswith(b"\x89PNG")
        assert image.stat().st_mode & 0o777 == 0o600
    assert len(list((storage / "pages" / str(file.id)).iterdir())) == 2


def test_image_only_pdf_is_scan(db, add):
    file = add(make_pdf(None))
    _work(db)
    assert (file.intake_status, file.kind) == ("done", "scan")
    (page,) = _pages(db, file)
    assert (page.text_source, page.text_layer) == ("ocr", None)


def test_legacy_font_is_not_used_as_text(db, add, monkeypatch):
    monkeypatch.setattr(detect, "LEGACY_FONTS", ("helvetica",))
    file = add(make_pdf(TEXT))
    _work(db)
    assert file.kind == "legacy_font"
    (page,) = _pages(db, file)
    assert (page.text_source, page.text_layer) == ("ocr", None)


def test_each_page_has_its_own_text_source(db, add, monkeypatch):
    """Ruling P4: one good page gives the kind pdf_text."""
    _change_text(monkeypatch, lambda text: text.replace("BAD", "\ue000"))
    file = add(make_pdf(None, TEXT, TEXT + "BAD" * 5))
    _work(db)
    assert file.kind == "pdf_text"
    assert [page.text_source for page in _pages(db, file)] == ["ocr", "text_layer", "ocr"]


def test_a_nul_character_does_not_stop_the_intake(db, add, monkeypatch):
    _change_text(monkeypatch, lambda text: text.strip() + "\x00")
    file = add(make_pdf(TEXT))
    _work(db)
    assert file.intake_status == "done"
    # The database cannot keep U+0000. The mark U+FFFD shows the position.
    assert _pages(db, file)[0].text_layer == TEXT + "\ufffd"


@pytest.mark.parametrize(
    ("data", "mime", "count"),
    [
        (make_image(".png"), "image/png", 1),
        (make_image(".jpg"), "image/jpeg", 1),
        (make_tiff(10, 20, 30), "image/tiff", 3),
    ],
    ids=["png", "jpeg", "tiff"],
)
def test_each_image_frame_is_a_page(db, add, data, mime, count):
    file = add(data, mime)
    _work(db)
    assert (file.intake_status, file.kind, file.page_count) == ("done", "scan", count)
    assert [page.number for page in _pages(db, file)] == list(range(1, count + 1))
    assert {page.text_source for page in _pages(db, file)} == {"ocr"}


@pytest.mark.parametrize("mime", ["text/plain", "application/xml", "application/json"])
def test_an_etext_has_no_pages(db, add, mime):
    """Ruling P2."""
    file = add(b"text", mime)
    _work(db)
    assert (file.intake_status, file.kind, file.page_count) == ("done", "etext", None)
    assert _pages(db, file) == []


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (make_pdf(TEXT, TEXT)[:-200], "cut off"),
        ((BACKEND_DIR / "tests/fixtures/password.pdf").read_bytes(), "password"),
        (make_pdf(), "no pages"),
        (b"%PDF-1.4\nnot a PDF\n%%EOF\n", "damaged"),
    ],
    ids=["cut-off", "password", "0-page", "damaged"],
)
def test_broken_pdf_fails_with_reason(db, add, data, reason):
    file = add(data)
    good = add(make_pdf(None))
    jobs = _work(db)
    assert [(job.status, job.attempts) for job in jobs] == [("done", 1), ("done", 1)]
    assert file.intake_status == "failed"
    assert reason in file.intake_error
    assert (file.kind, _pages(db, file)) == (None, [])
    # The worker continues with the next file.
    assert good.intake_status == "done"


def test_a_missing_stored_file_fails_with_reason(db, add, storage):
    file = add(make_pdf(TEXT))
    (storage / file.storage_path).unlink()
    assert [job.status for job in _work(db)] == ["done"]
    assert file.intake_status == "failed"
    assert file.intake_error


def test_a_bad_page_keeps_the_good_pages(db, add, monkeypatch):
    read = render.in_child

    def fail_on_two(task, path, *arguments):
        if arguments and arguments[0] == 1:
            raise render.BadFile("The PDF is damaged.")
        return read(task, path, *arguments)

    monkeypatch.setattr(render, "in_child", fail_on_two)
    file = add(make_pdf(TEXT, TEXT))
    _work(db)
    assert (file.intake_status, file.page_count) == ("failed", 2)
    assert file.intake_error == "Page 2: The PDF is damaged."
    assert [page.number for page in _pages(db, file)] == [1]


def test_an_unexpected_error_uses_the_job_retry(db, add, storage):
    file = add(make_pdf(TEXT))
    (storage / "pages").write_text("This file is in the place of the directory.")
    (job,) = _work(db)
    assert (job.status, job.attempts) == ("queued", 1)
    assert (file.intake_status, _pages(db, file)) == ("queued", [])


def test_intake_again_adds_no_duplicate_pages(db, add, storage):
    file = add(make_pdf(TEXT, None, TEXT))
    _work(db)
    first, second, third = _pages(db, file)
    kept = (first.id, third.id)
    image = storage / first.image_path
    image.write_bytes(b"old")
    db.delete(second)
    db.flush()
    service.start_intake(db, file)
    assert file.intake_status == "queued"
    _work(db)
    pages = _pages(db, file)
    assert [page.number for page in pages] == [1, 2, 3]
    assert (pages[0].id, pages[2].id) == kept
    assert image.read_bytes() == b"old"
    assert (file.intake_status, file.kind) == ("done", "pdf_text")


def test_a_long_file_uses_more_than_one_job(db, add, monkeypatch):
    """The database gets the pages in parts. So the user sees the progress."""
    monkeypatch.setattr(service, "PAGES_IN_JOB", 2)
    monkeypatch.setattr(detect, "LEGACY_FONTS", ("helvetica",))
    file = add(make_pdf(TEXT, None, None, None, None))
    run_one(db, HANDLERS)
    assert (file.intake_status, file.page_count, len(_pages(db, file))) == ("running", 5, 2)
    assert [job.status for job in _work(db)] == ["done", "done"]
    assert [page.number for page in _pages(db, file)] == [1, 2, 3, 4, 5]
    # Only the first job found the legacy font.
    assert (file.intake_status, file.kind) == ("done", "legacy_font")


def test_page_limit(db, add, monkeypatch):
    monkeypatch.setattr(service, "MAX_PAGES", 2)
    file = add(make_pdf(None, None, None))
    good = add(make_pdf(None, None))
    _work(db)
    assert (file.intake_status, _pages(db, file)) == ("failed", [])
    assert "3" in file.intake_error and "2" in file.intake_error
    assert good.intake_status == "done"


def test_page_image_needs_staff(db, client, add, storage):
    file = add(make_pdf(TEXT))
    _work(db)
    (page,) = _pages(db, file)
    url = f"/api/v1/pages/{page.id}/image"
    assert client.get(url).status_code == 401
    login_as(client, make_user(db, "reader"))
    assert client.get(url).status_code == 403
    login_as(client, make_user(db, "reviewer", totp=True))
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "private"
    assert response.content == (storage / page.image_path).read_bytes()
    unknown = client.get(f"/api/v1/pages/{uuid.uuid4()}/image")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "not_found")


def test_the_variants_of_a_page_image(db, client, add, storage):
    file = add(make_pdf(TEXT))
    _work(db)
    (page,) = _pages(db, file)
    login_as(client, make_user(db, "expert", totp=True))
    url = f"/api/v1/pages/{page.id}/image"
    assert client.get(url, params={"variant": "other"}).status_code == 422
    assert client.get(url, params={"variant": "clean"}).status_code == 404
    page.clean_image_path = f"pages/{file.id}/1-clean.png"
    db.flush()
    # The record is there, but the image is not.
    assert client.get(url, params={"variant": "clean"}).status_code == 404
    (storage / page.clean_image_path).write_bytes(b"clean")
    assert client.get(url, params={"variant": "clean"}).content == b"clean"
    assert client.get(url, params={"variant": "original"}).content != b"clean"


def test_list_the_files_and_the_pages(db, client, add):
    file = add(make_pdf(TEXT, None))
    broken = add(b"%PDF-1.4\n")
    _work(db)
    files_url = f"/api/v1/files?edition={file.edition_id}"
    pages_url = f"/api/v1/files/{file.id}/pages"
    for url in (files_url, pages_url):
        assert client.get(url).status_code == 401
    login_as(client, make_user(db, "reader"))
    for url in (files_url, pages_url):
        assert client.get(url).status_code == 403
    login_as(client, make_user(db, "reviewer", totp=True))
    first, second = client.get(files_url).json()
    assert (first["id"], first["kind"], first["page_count"]) == (str(file.id), "pdf_text", 2)
    assert (first["intake_status"], first["intake_error"]) == ("done", None)
    assert (second["id"], second["intake_status"]) == (str(broken.id), "failed")
    assert second["intake_error"] == broken.intake_error
    assert "storage_path" not in first
    pages = client.get(pages_url).json()
    assert [(page["number"], page["text_source"]) for page in pages] == [
        (1, "text_layer"),
        (2, "ocr"),
    ]
    assert set(pages[0]) == {"id", "number", "width", "height", "text_source"}
    for url in (f"/api/v1/files?edition={uuid.uuid4()}", f"/api/v1/files/{uuid.uuid4()}/pages"):
        assert client.get(url).status_code == 404


def test_run_the_intake_again(db, client, add):
    file = add(b"%PDF-1.4\n")
    _work(db)
    url = f"/api/v1/files/{file.id}/intake"
    headers = login_as(client, make_user(db, "reviewer", totp=True))
    assert client.post(url, headers=headers).status_code == 403
    actor = make_user(db, "developer", totp=True)
    headers = login_as(client, actor)
    assert client.post(url).json()["error"]["code"] == "csrf"
    assert db.execute(select(Job).where(Job.status == "queued")).all() == []

    response = client.post(url, headers=headers)
    assert response.status_code == 202, response.text
    assert (response.json()["intake_status"], response.json()["intake_error"]) == ("queued", None)
    job = db.execute(select(Job).where(Job.status == "queued")).scalar_one()
    assert job.payload == {"file_id": str(file.id)}
    entry = db.execute(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1)).scalar_one()
    assert (entry.action, entry.target_type) == ("intake.start", "file")
    assert (entry.target_id, entry.actor_id) == (str(file.id), actor.id)
    unknown = client.post(f"/api/v1/files/{uuid.uuid4()}/intake", headers=headers)
    assert unknown.status_code == 404


def test_the_database_refuses_a_second_page_with_the_same_number(db, add):
    file = add(make_pdf(TEXT))
    _work(db)
    db.add(Page(file_id=file.id, number=1, image_path="x", width=1, height=1, text_source="ocr"))
    with pytest.raises(IntegrityError, match="pages_file_id_number_key"):
        db.flush()


def test_the_worker_has_the_intake_handler():
    assert HANDLERS["intake_file"] is service.run_intake


def _fail_at_the_last_attempt(db, storage):
    """Cause an unexpected error in the last attempt of each queued intake job."""
    pages = storage / "pages"
    if pages.exists():
        pages.rename(storage / "old-pages")
    pages.write_text("This file is in the place of the directory.")
    for job in db.execute(select(Job).where(Job.status == "queued")).scalars():
        job.attempts = MAX_ATTEMPTS - 1
    db.flush()
    return _work(db)


def test_the_last_failed_attempt_gives_a_failed_file(db, add, storage):
    """Ruling P19."""
    file = add(make_pdf(TEXT))
    assert [job.status for job in _fail_at_the_last_attempt(db, storage)] == ["failed"]
    assert file.intake_status == "failed"
    assert str(MAX_ATTEMPTS) in file.intake_error
    assert "Error" not in file.intake_error


def test_a_long_file_that_stops_becomes_failed(db, add, storage, monkeypatch):
    monkeypatch.setattr(service, "PAGES_IN_JOB", 1)
    file = add(make_pdf(TEXT, TEXT))
    run_one(db, HANDLERS)
    assert file.intake_status == "running"
    _fail_at_the_last_attempt(db, storage)
    assert (file.intake_status, len(_pages(db, file))) == ("failed", 1)


@pytest.mark.parametrize(
    ("status", "reason"), [("done", None), ("failed", "The PDF has a password.")]
)
def test_a_duplicate_job_that_fails_does_not_change_the_file(db, add, storage, status, reason):
    file = add(make_pdf(TEXT))
    file.intake_status, file.intake_error = status, reason
    assert [job.status for job in _fail_at_the_last_attempt(db, storage)] == ["failed"]
    assert (file.intake_status, file.intake_error) == (status, reason)


def _ocr_pages(db):
    query = select(Page.number).join(Job, Job.payload["page_id"].astext == cast(Page.id, String))
    return sorted(db.execute(query.where(Job.type == "ocr_page")).scalars())


def test_the_intake_queues_the_ocr_of_the_scanned_pages(db, add, storage, monkeypatch):
    """Ruling P1. A second intake does not queue the OCR again."""
    monkeypatch.setattr(service, "PAGES_IN_JOB", 2)
    file = add(make_pdf(None, TEXT, None))
    _work(db)
    assert _ocr_pages(db) == [1, 3]
    service.start_intake(db, file)
    _work(db)
    assert _ocr_pages(db) == [1, 3]


def test_a_bad_page_does_not_stop_the_ocr_of_the_good_pages(db, add, monkeypatch):
    read = render.in_child

    def fail(task, path, *arguments):
        if task == "page" and arguments[0] == 1:
            raise render.BadFile("The PDF is damaged.")
        return read(task, path, *arguments)

    monkeypatch.setattr(render, "in_child", fail)
    file = add(make_pdf(None, None))
    _work(db)
    assert file.intake_status == "failed"
    assert _ocr_pages(db) == [1]
