import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import require_roles, user_roles
from app.modules.auth.models import User
from app.modules.intake.models import Page
from app.modules.ocr import service
from app.modules.ocr.diff import agreement, diff_runs

router = APIRouter(prefix="/api/v1", tags=["ocr"])
writer = Depends(require_roles("developer", "superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))


class OcrLineOut(BaseModel):
    text: str
    confidence: float
    box: list[int]


class OcrRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    engine: str
    engine_version: str
    text: str
    confidence: float
    lines: list[OcrLineOut]
    created_at: datetime


class PageOcrOut(BaseModel):
    """The results are complete only if the status is "done". An old result can also be here."""

    page_id: uuid.UUID
    # The status of the last OCR job of the page. It is null if the page has no job.
    status: str | None
    error: str | None
    a: OcrRunOut | None
    b: OcrRunOut | None


def _get_page(session: Session, page_id: uuid.UUID) -> Page:
    page = session.get(Page, page_id)
    if page is None:
        raise AppError(404, "not_found", "The page does not exist.")
    return page


def _state(session: Session, page: Page) -> PageOcrOut:
    job = service.latest_job(session, page.id)
    runs = service.latest_runs(session, page.id)
    return PageOcrOut.model_validate(
        {
            "page_id": page.id,
            "status": job and job.status,
            # A good attempt does not remove the error of an attempt before it.
            "error": None if job is None or job.status == "done" else job.error,
            "a": runs.get("a"),
            "b": runs.get("b"),
        }
    )


@router.get("/pages/{page_id}/ocr", response_model=PageOcrOut)
def page_ocr(page_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION) -> PageOcrOut:
    return _state(session, _get_page(session, page_id))


@router.post("/pages/{page_id}/ocr", status_code=202, response_model=PageOcrOut)
def run_page_ocr(
    page_id: uuid.UUID, actor: User = writer, session: Session = DB_SESSION
) -> PageOcrOut:
    page = _get_page(session, page_id)
    job = service.start_ocr(session, page.id)
    held = {role for role, _ in user_roles(session, actor)}
    record(
        session,
        actor_id=actor.id,
        actor_role="superadmin" if "superadmin" in held else "developer",
        action="ocr.start",
        target_type="page",
        target_id=str(page.id),
        after={"job_id": str(job.id)},
    )
    return _state(session, page)


class SpanOut(BaseModel):
    text: str
    same: bool


class DiffRowOut(BaseModel):
    """The box is in pixels of the clean image. It is the box of A, or of B if A has no line."""

    line_a: str | None
    line_b: str | None
    box: list[int] | None
    spans_a: list[SpanOut]
    spans_b: list[SpanOut]


class PageDiffOut(BaseModel):
    page_id: uuid.UUID
    rows: list[DiffRowOut]
    # 2 x equal clusters / all clusters of both runs. Two empty runs give 1.0.
    agreement: float


@router.get("/pages/{page_id}/diff", response_model=PageDiffOut)
def page_diff(
    page_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> PageDiffOut:
    state = _state(session, _get_page(session, page_id))
    if state.status != "done" or state.a is None or state.b is None:
        raise AppError(409, "ocr_not_ready", "The OCR of the page is not complete.")
    runs = service.latest_runs(session, page_id)
    rows = diff_runs(runs["a"], runs["b"])
    return PageDiffOut.model_validate(
        {"page_id": page_id, "rows": rows, "agreement": agreement(rows)}, from_attributes=True
    )
