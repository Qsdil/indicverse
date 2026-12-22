import math
import os
import tempfile
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

import cv2
from sqlalchemy import Select, String, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.intake.models import Page
from app.modules.jobs.models import Job
from app.modules.jobs.service import JobFailed, enqueue, run_now
from app.modules.ocr.cleanup import Image, Profile, clean
from app.modules.ocr.engines import EngineError, OcrEngine, load_engine
from app.modules.ocr.models import OcrRun
from app.modules.register.models import SourceFile

# The cleanup of this number of pixels takes about one minute. An A3 page at 300 DPI has less.
MAX_CLEAN_PIXELS = 18_000_000


def start_ocr(session: Session, page_id: uuid.UUID) -> Job:
    """Queue the OCR of one page. The old results stay.

    If an OCR job of the page is not complete, give this job and add no second one. Two jobs at
    the same time can give a result A and a result B that are not a pair. A job that waits for a
    new attempt then starts now.
    """
    # With the lock, a second request waits. Then it finds the job of the first request.
    session.execute(select(Page.id).where(Page.id == page_id).with_for_update(key_share=True))
    query = job_of_page(page_id).where(Job.status.in_(("queued", "running")))
    waiting = session.execute(query.order_by(Job.created_at, Job.id).limit(1)).scalar_one_or_none()
    if waiting is None:
        return enqueue(session, "ocr_page", {"page_id": str(page_id)})
    run_now(session, waiting)
    return waiting


def queue_ocr(session: Session, file_id: uuid.UUID) -> int:
    """Queue the OCR of each scanned page that has no OCR job and no result. Return their number."""
    # With the lock, two calls at the same time cannot queue the same page.
    file = select(SourceFile.id).where(SourceFile.id == file_id)
    session.execute(file.with_for_update(key_share=True))
    job = select(Job.id).where(
        Job.type == "ocr_page", Job.payload["page_id"].astext == sql_cast(Page.id, String)
    )
    run = select(OcrRun.id).where(OcrRun.page_id == Page.id)
    query = select(Page.id).where(
        Page.file_id == file_id, Page.text_source == "ocr", ~job.exists(), ~run.exists()
    )
    pages = session.execute(query.order_by(Page.number)).scalars().all()
    for page_id in pages:
        start_ocr(session, page_id)
    return len(pages)


def _read_page(path: Path) -> Image:
    """Read the gray page image. Make it smaller if it has too many pixels for the cleanup."""
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE) if path.is_file() else None
    if image is None:
        raise JobFailed("The page image is missing or damaged.")
    scale = math.sqrt(MAX_CLEAN_PIXELS / image.size)
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return cast(Image, image)


def _write_png(path: Path, image: Image) -> None:
    """Write to a temporary name first, so a reader never finds a part of an image."""
    handle, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(cv2.imencode(".png", image)[1].tobytes())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _reason(slot: str, engine: OcrEngine, error: Exception) -> str:
    return f"Engine {slot.upper()} ({engine.name}): {error}"


def run_ocr(session: Session, payload: dict[str, Any]) -> None:
    """Read a page with engine A, then with engine B. Add one result for each engine.

    The job needs the two engines. It examines them before the slow cleanup. If engine A fails,
    the job stops, and engine B does not run. If engine B fails, the job also fails, but the
    result of engine A stays.
    """
    settings = get_settings()
    engines = {"a": load_engine(settings.ocr_engine_a), "b": load_engine(settings.ocr_engine_b)}
    versions = {}
    for slot, engine in engines.items():
        try:
            versions[slot] = engine.version
        except Exception as error:
            # The page is not the cause. A person can correct the computer before the next attempt.
            raise JobFailed(_reason(slot, engine, error), retry=True) from error
    page = session.get_one(Page, uuid.UUID(payload["page_id"]))
    original = Path(settings.storage_dir) / page.image_path
    image = _read_page(original)
    clean_a = original.with_suffix(".clean.png")
    _write_png(clean_a, clean(image, "a").image)
    page.clean_image_path = str(Path(page.image_path).with_suffix(".clean.png"))
    with tempfile.TemporaryDirectory() as folder:
        clean_b = Path(folder) / "b.png"
        images: dict[Profile, Path] = {"a": clean_a, "b": clean_b}
        for slot, engine in engines.items():
            try:
                if engine.cleanup_profile == "b" and not clean_b.exists():
                    _write_png(clean_b, clean(image, "b").image)
                result = engine.read(images[engine.cleanup_profile])
            except Exception as error:
                # Only an EngineError shows that a second try cannot help.
                retry = not isinstance(error, EngineError)
                raise JobFailed(_reason(slot, engine, error), retry=retry) from error
            session.add(
                OcrRun(
                    page_id=page.id,
                    slot=slot,
                    engine=engine.name,
                    engine_version=versions[slot],
                    text=result.text,
                    confidence=result.confidence,
                    lines=[asdict(line) for line in result.lines],
                )
            )


def job_of_page(page_id: uuid.UUID) -> Select[Job]:
    """Give the query for the OCR jobs of a page."""
    return select(Job).where(Job.type == "ocr_page", Job.payload["page_id"].astext == str(page_id))


def latest_job(session: Session, page_id: uuid.UUID) -> Job | None:
    """Give the last OCR job of a page. Its status shows if the results are complete."""
    query = job_of_page(page_id).order_by(Job.created_at.desc(), Job.id).limit(1)
    return session.execute(query).scalar_one_or_none()


def latest_runs(session: Session, page_id: uuid.UUID) -> dict[str, OcrRun]:
    """Give the last result of each slot that has one."""
    query = select(OcrRun).where(OcrRun.page_id == page_id).ext(distinct_on(OcrRun.slot))
    runs = session.execute(query.order_by(OcrRun.slot, OcrRun.created_at.desc(), OcrRun.id))
    return {run.slot: run for run in runs.scalars()}


def active_files(session: Session, file_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Give each of these files that has an OCR job that waits or runs."""
    query = (
        select(Page.file_id)
        .join(Job, Job.payload["page_id"].astext == sql_cast(Page.id, String))
        .where(
            Job.type == "ocr_page",
            Job.status.in_(("queued", "running")),
            Page.file_id.in_(file_ids),
        )
        .distinct()
    )
    return set(session.execute(query).scalars())


def problem_pages(session: Session, file_ids: list[uuid.UUID]) -> list[tuple[Page, Job]]:
    """Give each page of these files that has a problem with its last OCR job.

    The job failed, or it has an error and waits for a new attempt.
    """
    query = (
        select(Page, Job)
        .join(Job, Job.payload["page_id"].astext == sql_cast(Page.id, String))
        .where(Job.type == "ocr_page", Page.file_id.in_(file_ids))
        .ext(distinct_on(Page.id))
        .order_by(Page.id, Job.created_at.desc(), Job.id)
    )
    found = [
        (page, job)
        for page, job in session.execute(query)
        if job.status == "failed" or (job.status == "queued" and job.error)
    ]
    return sorted(found, key=lambda item: item[0].number)
