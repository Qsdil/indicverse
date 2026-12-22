import os
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import Area, User
from app.modules.intake import render
from app.modules.intake.detect import classify_text_layer
from app.modules.intake.models import Page
from app.modules.intake.parsers import ParseResult, parse_pdf_text, parse_plain, parse_tei
from app.modules.jobs.models import Job
from app.modules.jobs.service import MAX_ATTEMPTS, enqueue, on_failure, run_now
from app.modules.ocr.service import queue_ocr
from app.modules.register.models import Edition, Source, SourceFile, file_path
from app.modules.texts.segment import add_limit_issues, import_passages

MAX_PAGES = 2000
# A job reads only some pages and then queues the next job. So the user sees the progress, and the
# other jobs do not wait for a long file.
PAGES_IN_JOB = 20
# The e-text parsers read these types. They have no pages to show.
ETEXT_TYPES = {"text/plain", "application/json", "application/xml"}


def start_intake(session: Session, file: SourceFile) -> Job:
    """Queue the intake of a file. A file that has all its pages does not change.

    If an intake job of the file is not complete, give this job and add no second one.
    """
    # With the lock, a second request waits. Then it finds the job of the first request.
    session.execute(
        select(SourceFile.id).where(SourceFile.id == file.id).with_for_update(key_share=True)
    )
    query = select(Job).where(
        Job.type == "intake_file",
        Job.payload["file_id"].astext == str(file.id),
        Job.status.in_(("queued", "running")),
    )
    waiting = session.execute(query.order_by(Job.created_at, Job.id).limit(1)).scalar_one_or_none()
    if waiting is None or file.intake_status not in ("queued", "running"):
        file.intake_status = "queued"
        file.intake_error = None
    if waiting is None:
        return enqueue(session, "intake_file", {"file_id": str(file.id)})
    run_now(session, waiting)
    return waiting


def _add_page(session: Session, file: SourceFile, source: Path, number: int) -> bool:
    """Make the image and the record of a page. Tell if the page has a legacy font."""
    storage = Path(get_settings().storage_dir)
    image_path = f"pages/{file.id}/{number}.png"
    directory = storage / "pages" / str(file.id)
    directory.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=directory, suffix=".tmp")
    os.close(handle)
    try:
        page = render.in_child("page", source, number - 1, name)
        os.replace(name, storage / image_path)
    finally:
        Path(name).unlink(missing_ok=True)
    found = classify_text_layer(page["text"], page["fonts"])
    # PostgreSQL cannot keep U+0000.
    text = page["text"].replace("\x00", "\ufffd") if found == "ok" else None
    session.add(
        Page(
            file_id=file.id,
            number=number,
            image_path=image_path,
            width=page["width"],
            height=page["height"],
            text_layer=text,
            text_source="ocr" if text is None else "text_layer",
        )
    )
    return found == "legacy_font"


def run_intake(session: Session, payload: dict[str, Any]) -> None:
    """Add the missing pages of a file. Do not change the pages that are there.

    A bad file gets the status "failed" and the reason, and the job is done. A second try cannot
    correct it. Each other error goes to the retry of the job.
    """
    file = session.get_one(SourceFile, uuid.UUID(payload["file_id"]))
    if file.mime in ETEXT_TYPES:
        file.kind = "etext"
        file.intake_status = "done"
        return
    known = set(session.execute(select(Page.number).where(Page.file_id == file.id)).scalars())
    source = file_path(file, get_settings().storage_dir)
    legacy = file.kind == "legacy_font"
    page_count = file.page_count
    status, reason = "done", None
    try:
        if not source.is_file():
            raise render.BadFile("The stored file is missing.")
        page_count = render.in_child("count", source)["pages"]
        if page_count > MAX_PAGES:
            raise render.BadFile(f"The file has {page_count} pages. The maximum is {MAX_PAGES}.")
        missing = [number for number in range(1, page_count + 1) if number not in known]
        for number in missing[:PAGES_IN_JOB]:
            try:
                legacy |= _add_page(session, file, source, number)
            except render.BadFile as error:
                raise render.BadFile(f"Page {number}: {error}") from error
        if len(missing) > PAGES_IN_JOB:
            status = "running"
            enqueue(session, "intake_file", payload)
    except render.BadFile as error:
        status, reason = "failed", str(error)
    sources = set(
        session.execute(select(Page.text_source).where(Page.file_id == file.id)).scalars()
    )
    # Change the file only here. An earlier change locks its row while the pages are made.
    file.page_count = page_count
    file.intake_status = status
    file.intake_error = reason
    if sources:
        text_kind = "pdf_text" if "text_layer" in sources else "scan"
        file.kind = "legacy_font" if legacy else text_kind
    queue_ocr(session, file.id)


def _set_failed(session: Session, payload: dict[str, Any]) -> None:
    """Show that no job will complete the file. Keep the result of a different job."""
    query = select(SourceFile).where(SourceFile.id == uuid.UUID(payload["file_id"]))
    # The lock gives the last committed state. A different worker can complete the file now.
    query = query.with_for_update(key_share=True).execution_options(populate_existing=True)
    file = session.execute(query).scalar_one()
    if file.intake_status in ("queued", "running"):
        file.intake_status = "failed"
        file.intake_error = (
            f"The intake stopped after {MAX_ATTEMPTS} attempts because of an error in the system. "
            "Run the intake again."
        )


on_failure("intake_file", _set_failed)


@dataclass
class Preview:
    kind: str
    result: ParseResult
    # The numbers of the pages that have no text. A person must run the OCR for them.
    ocr_pages: list[int]


def _pdf_text(session: Session, file: SourceFile) -> tuple[list[str], list[int]]:
    """Return the text of each page, and the numbers of the pages that need OCR.

    A page without text gives an empty text. So each page keeps its number.
    """
    query = select(Page).where(Page.file_id == file.id).order_by(Page.number)
    texts: list[str] = []
    ocr_pages: list[int] = []
    for page in session.execute(query).scalars():
        if page.text_source == "text_layer" and page.text_layer is not None:
            texts.append(page.text_layer)
        else:
            texts.append("")
            ocr_pages.append(page.number)
    return texts, ocr_pages


def parse_file(session: Session, file: SourceFile) -> Preview:
    """Read the verses of a file that has text. A scan and a legacy font need OCR first."""
    if file.intake_status != "done":
        raise AppError(409, "intake_not_done", "The intake of the file is not done.")
    if file.kind == "scan":
        raise AppError(409, "needs_ocr", "The file is a scan. Run the OCR before the parse.")
    if file.kind == "legacy_font":
        raise AppError(409, "legacy_font", "The text layer of the file has a legacy font.")
    code = session.execute(
        select(Source.code)
        .join(Edition, Edition.source_id == Source.id)
        .where(Edition.id == file.edition_id)
    ).scalar_one()
    if file.kind == "pdf_text":
        texts, ocr_pages = _pdf_text(session, file)
        result = add_limit_issues(parse_pdf_text(texts, code, ocr_pages))
        return Preview("pdf_text", result, ocr_pages)
    if file.kind != "etext" or file.mime not in ("text/plain", "application/xml"):
        raise AppError(422, "unsupported_type", "No parser reads this type of file.")
    path = file_path(file, get_settings().storage_dir)
    if not path.is_file():
        raise AppError(404, "not_found", "The stored file is missing.")
    data = path.read_bytes()
    if file.mime == "application/xml":
        return Preview("etext", add_limit_issues(parse_tei(data, code)), [])
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AppError(422, "invalid_text", "The text file is not UTF-8.") from None
    return Preview("etext", add_limit_issues(parse_plain(text, code)), [])


def import_parsed(
    session: Session, file: SourceFile, area: Area, refs: list[str], actor: User, role: str
) -> int:
    """Send the selected passages of a file to the review. Return their number.

    A passage with an issue can be imported, because a person selected it.
    """
    result = parse_file(session, file).result
    wanted = import_passages(session, file, result, area, refs, actor, role)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="intake.import_parsed",
        target_type="file",
        target_id=str(file.id),
        after={"area": area, "refs": wanted},
    )
    return len(wanted)
