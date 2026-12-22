import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import cv2
import numpy as np
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.audit.models import AuditEntry
from app.modules.intake.models import Page
from app.modules.jobs.models import Job
from app.modules.jobs.service import MAX_ATTEMPTS, enqueue, run_one
from app.modules.ocr import service
from app.modules.ocr.engines import EngineError
from app.modules.ocr.models import OcrRun
from app.modules.ocr.service import queue_ocr, start_ocr
from app.modules.register.models import Edition, Source, SourceFile
from app.worker import HANDLERS
from tests.conftest import login_as, make_user
from tests.ocr import fake_engines


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def use_engines(monkeypatch):
    """Select the engines by their names in tests/ocr/fake_engines.py."""
    for name in ("a", "b", "blank_a", "blank_b"):
        monkeypatch.setattr(getattr(fake_engines, name), "images", [])

    def use(a, b):
        monkeypatch.setattr(get_settings(), "ocr_engine_a", f"tests.ocr.fake_engines:{a}")
        monkeypatch.setattr(get_settings(), "ocr_engine_b", f"tests.ocr.fake_engines:{b}")

    use("a", "b")
    return use


@pytest.fixture
def file(db):
    source = Source(code="T", title_en="T", period="ancient", area="gita_yoga")
    db.add(source)
    db.flush()
    edition = Edition(source_id=source.id, code="T-1", title="T")
    db.add(edition)
    db.flush()
    file = SourceFile(
        edition_id=edition.id,
        file_name="a",
        sha256="a" * 64,
        mime="application/pdf",
        size=1,
        storage_path="aa/a",
    )
    db.add(file)
    db.flush()
    return file


@pytest.fixture
def add_page(db, file, storage):
    """Add a page with a gray image that has a dark bar."""

    def add(number=1, text_source="ocr", image=None):
        if image is None:
            image = np.full((200, 160), 230, np.uint8)
            image[50:60, 20:140] = 20
        path = storage / "pages" / str(file.id) / f"{number}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(cv2.imencode(".png", image)[1].tobytes())
        page = Page(
            file_id=file.id,
            number=number,
            image_path=str(path.relative_to(storage)),
            width=image.shape[1],
            height=image.shape[0],
            text_source=text_source,
        )
        db.add(page)
        db.flush()
        return page

    return add


def _run(db, page, attempts=0):
    """Make one job for the page and run one attempt."""
    job = enqueue(db, "ocr_page", {"page_id": str(page.id)})
    job.attempts = attempts
    db.flush()
    assert run_one(db, HANDLERS).id == job.id
    return job


def _runs(db, page):
    query = select(OcrRun).where(OcrRun.page_id == page.id).order_by(OcrRun.created_at)
    return list(db.execute(query).scalars())


def _read(data):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)


def test_ocr_job_stores_two_runs(db, add_page, storage):
    page = add_page()
    original = (storage / page.image_path).read_bytes()
    assert _run(db, page).status == "done"
    a, b = _runs(db, page)
    assert (a.slot, a.engine, a.engine_version, a.text) == ("a", "fake_a", "1", "कर्म a")
    assert (b.slot, b.engine, b.engine_version, b.text) == ("b", "fake_b", "1", "कर्म b")
    assert a.confidence == pytest.approx(0.9)
    assert a.lines == [{"text": "कर्म a", "confidence": 0.9, "box": [1, 2, 3, 4]}]
    # Ruling P12: the clean image of profile a stays next to the original.
    assert page.clean_image_path == f"pages/{page.file_id}/1.clean.png"
    folder = (storage / page.image_path).parent
    assert sorted(path.name for path in folder.iterdir()) == ["1.clean.png", "1.png"]
    cleaned = storage / page.clean_image_path
    assert cleaned.stat().st_mode & 0o777 == 0o600
    assert (storage / page.image_path).read_bytes() == original
    # Each engine gets the clean image of its own profile.
    assert fake_engines.a.images == [cleaned.read_bytes()]
    (image_b,) = fake_engines.b.images
    assert image_b != cleaned.read_bytes()
    assert set(np.unique(_read(image_b))) == {0, 255}


def test_a_new_run_adds_rows(db, add_page):
    page = add_page()
    _run(db, page)
    _run(db, page)
    assert sorted(run.slot for run in _runs(db, page)) == ["a", "a", "b", "b"]


def test_blank_page_gives_empty_run(db, add_page, use_engines):
    use_engines("blank_a", "blank_b")
    page = add_page(image=np.full((200, 160), 255, np.uint8))
    assert _run(db, page).status == "done"
    assert [(run.slot, run.text, run.confidence, run.lines) for run in _runs(db, page)] == [
        ("a", "", 0.0, []),
        ("b", "", 0.0, []),
    ]


def test_engine_timeout_fails_the_job_with_reason(db, add_page, monkeypatch):
    error = EngineError("Tesseract needs more than 120 seconds for the page.")
    monkeypatch.setattr(fake_engines.b, "error", error)
    page = add_page()
    job = _run(db, page)
    assert (job.status, job.attempts) == ("failed", 1)
    assert job.error == "Engine B (fake_b): Tesseract needs more than 120 seconds for the page."
    # The result of engine A and the clean image stay.
    assert [run.slot for run in _runs(db, page)] == ["a"]
    assert page.clean_image_path is not None


def test_a_system_error_of_an_engine_uses_the_job_retry(db, add_page, monkeypatch):
    monkeypatch.setattr(fake_engines.b, "error", RuntimeError("The system stopped it (SIGKILL)."))
    page = add_page()
    job = _run(db, page)
    assert job.status == "queued"
    assert job.error == "Engine B (fake_b): The system stopped it (SIGKILL)."
    assert _runs(db, page) == []
    db.execute(delete(Job))
    job = _run(db, page, attempts=MAX_ATTEMPTS - 1)
    assert job.status == "failed"
    assert [run.slot for run in _runs(db, page)] == ["a"]


def test_a_bad_engine_path_stops_the_job_at_the_start(db, add_page, use_engines):
    use_engines("a", "nothing")
    page = add_page()
    job = _run(db, page)
    assert job.status == "queued"
    assert "'tests.ocr.fake_engines:nothing'" in job.error
    assert fake_engines.a.images == []
    assert page.clean_image_path is None


@pytest.mark.parametrize("data", [None, b"not an image"], ids=["missing", "damaged"])
def test_a_bad_page_image_fails_the_job(db, add_page, storage, data):
    page = add_page()
    path = storage / page.image_path
    path.unlink()
    if data:
        path.write_bytes(data)
    job = _run(db, page)
    assert (job.status, job.error) == ("failed", "The page image is missing or damaged.")


def test_a_large_page_becomes_smaller_before_the_cleanup(db, add_page, storage, monkeypatch):
    """M8: the time of the cleanup increases with the number of pixels."""
    monkeypatch.setattr(service, "MAX_CLEAN_PIXELS", 8000)
    page = add_page()
    _run(db, page)
    assert _read((storage / page.clean_image_path).read_bytes()).shape == (100, 80)
    assert _read(fake_engines.b.images[0]).shape == (100, 80)


@pytest.mark.parametrize("slot", ["a", "b"])
def test_an_engine_that_is_not_ready_stops_the_job_before_the_cleanup(
    db, add_page, monkeypatch, slot
):
    class NotReady(fake_engines.FakeEngine):
        @property
        def version(self):
            raise RuntimeError("The program is missing.")

    monkeypatch.setattr(fake_engines, slot, NotReady("not_ready", slot))
    monkeypatch.setattr(service, "clean", lambda *a: pytest.fail("The cleanup must not run."))
    page = add_page()
    job = _run(db, page)
    assert job.status == "queued"
    assert job.error == f"Engine {slot.upper()} (not_ready): The program is missing."
    assert _runs(db, page) == []


def _queued(db):
    query = select(Job.payload["page_id"].astext).where(Job.type == "ocr_page")
    return set(db.execute(query).scalars())


def test_queue_ocr_makes_one_job_for_each_ocr_page(db, file, add_page):
    pages = [add_page(1), add_page(2, text_source="text_layer"), add_page(3)]
    assert queue_ocr(db, file.id) == 2
    assert _queued(db) == {str(pages[0].id), str(pages[2].id)}


def test_queue_ocr_again_ignores_the_pages_with_a_job_or_a_run(db, file, add_page):
    with_job, with_run, new = add_page(1), add_page(2), add_page(3)
    _run(db, with_job).status = "failed"
    _run(db, with_run)
    db.execute(delete(OcrRun).where(OcrRun.page_id == with_job.id))
    db.execute(delete(Job).where(Job.payload["page_id"].astext == str(with_run.id)))
    assert queue_ocr(db, file.id) == 1
    assert _queued(db) == {str(with_job.id), str(new.id)}


def test_the_ocr_route_queues_a_job(db, client, add_page):
    page = add_page()
    headers = login_as(client, make_user(db, "developer", totp=True))
    url = f"/api/v1/pages/{page.id}/ocr"
    assert client.post(url).status_code == 403
    assert _queued(db) == set()
    response = client.post(url, headers=headers)
    assert response.status_code == 202, response.text
    assert response.json() == {
        "page_id": str(page.id),
        "status": "queued",
        "error": None,
        "a": None,
        "b": None,
    }
    assert _queued(db) == {str(page.id)}
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "ocr.start")).scalar_one()
    assert (entry.target_type, entry.target_id, entry.actor_role) == (
        "page",
        str(page.id),
        "developer",
    )
    assert client.post(f"/api/v1/pages/{uuid.uuid4()}/ocr", headers=headers).status_code == 404


def test_only_a_developer_and_a_superadmin_can_start_the_ocr(db, client, add_page):
    url = f"/api/v1/pages/{add_page().id}/ocr"
    assert client.get(url).status_code == 401
    for role, area, status in (
        ("reviewer", "gita_yoga", 403),
        ("expert", "gita_yoga", 403),
        ("superadmin", None, 202),
    ):
        headers = login_as(client, make_user(db, role, area=area, totp=True))
        assert client.post(url, headers=headers).status_code == status
        assert client.get(url).status_code == 200


def test_the_ocr_route_gives_the_latest_run_of_each_slot(db, client, add_page, monkeypatch):
    page = add_page()
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    url = f"/api/v1/pages/{page.id}/ocr"
    assert client.get(url).json() == {
        "page_id": str(page.id),
        "status": None,
        "error": None,
        "a": None,
        "b": None,
    }
    _run(db, page)
    monkeypatch.setattr(fake_engines.a, "text", "new a")
    monkeypatch.setattr(fake_engines.b, "text", "new b")
    _run(db, page)
    body = client.get(url).json()
    assert (body["status"], body["error"]) == ("done", None)
    assert (body["a"]["text"], body["b"]["text"]) == ("new a", "new b")
    assert body["a"]["engine"] == "fake_a"
    assert body["a"]["engine_version"] == "1"
    assert body["a"]["confidence"] == pytest.approx(0.9)
    assert body["a"]["lines"] == [{"text": "new a", "confidence": 0.9, "box": [1, 2, 3, 4]}]
    assert client.get(f"/api/v1/pages/{uuid.uuid4()}/ocr").status_code == 404


def test_a_page_without_the_second_result_does_not_look_complete(db, client, add_page, monkeypatch):
    """An old result of engine B must not hide that the last job failed."""
    page = add_page()
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    _run(db, page)
    monkeypatch.setattr(fake_engines.b, "error", EngineError("Too slow."))
    _run(db, page)
    body = client.get(f"/api/v1/pages/{page.id}/ocr").json()
    assert (body["status"], body["error"]) == ("failed", "Engine B (fake_b): Too slow.")


def test_an_old_error_is_not_shown_after_a_good_attempt(db, client, add_page, monkeypatch):
    page = add_page()
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    monkeypatch.setattr(fake_engines.b, "error", RuntimeError("stopped"))
    job = _run(db, page)
    monkeypatch.setattr(fake_engines.b, "error", None)
    job.run_after = func.now() - timedelta(seconds=1)
    db.flush()
    run_one(db, HANDLERS)
    body = client.get(f"/api/v1/pages/{page.id}/ocr").json()
    assert (body["status"], body["error"]) == ("done", None)


@pytest.mark.parametrize("status", ["queued", "running"])
def test_a_page_with_a_waiting_job_gets_no_second_job(db, client, add_page, status):
    page, other = add_page(1), add_page(2)
    job = enqueue(db, "ocr_page", {"page_id": str(page.id)})
    job.status = status
    db.flush()
    assert start_ocr(db, page.id).id == job.id
    assert start_ocr(db, other.id).id != job.id
    headers = login_as(client, make_user(db, "developer", totp=True))
    response = client.post(f"/api/v1/pages/{page.id}/ocr", headers=headers)
    assert (response.status_code, response.json()["status"]) == (202, status)
    assert db.execute(select(func.count()).select_from(Job)).scalar_one() == 2


@pytest.mark.parametrize("status", ["done", "failed"])
def test_a_page_with_a_completed_job_gets_a_new_job(db, add_page, status):
    page = add_page()
    job = enqueue(db, "ocr_page", {"page_id": str(page.id)})
    job.status = status
    db.flush()
    assert start_ocr(db, page.id).id != job.id


def test_two_requests_at_the_same_time_queue_one_job(engine):
    """The two requests need two transactions, so the test commits and cleans its own rows."""
    with Session(engine) as setup:
        source = Source(code=uuid.uuid4().hex[:8], title_en="T", period="a", area="gita_yoga")
        setup.add(source)
        setup.flush()
        edition = Edition(source_id=source.id, code=uuid.uuid4().hex[:8], title="T")
        setup.add(edition)
        setup.flush()
        file = SourceFile(
            edition_id=edition.id,
            file_name="a",
            sha256=uuid.uuid4().hex * 2,
            mime="application/pdf",
            size=1,
            storage_path="aa/a",
        )
        setup.add(file)
        setup.flush()
        page = Page(file_id=file.id, number=1, image_path="x", width=1, height=1, text_source="ocr")
        setup.add(page)
        setup.commit()
        ids = {Page: page.id, SourceFile: file.id, Edition: edition.id, Source: source.id}

    def second_request():
        with Session(engine) as session:
            job_id = start_ocr(session, ids[Page]).id
            session.commit()
            return job_id

    try:
        with Session(engine) as first, ThreadPoolExecutor(1) as pool:
            job_id = start_ocr(first, ids[Page]).id
            second = pool.submit(second_request)
            # The second request waits for the first one.
            with pytest.raises(TimeoutError):
                second.result(timeout=0.5)
            first.commit()
            assert second.result(timeout=10) == job_id
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(Job).where(Job.payload["page_id"].astext == str(ids[Page])))
            for model, row_id in ids.items():
                cleanup.execute(delete(model).where(model.id == row_id))
            cleanup.commit()
