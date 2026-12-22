import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import DB_SESSION
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import require_roles, user_roles
from app.modules.auth.models import Area, User
from app.modules.intake import service
from app.modules.intake.models import Page
from app.modules.ocr.service import active_files, problem_pages
from app.modules.register.models import Edition, SourceFile
from app.modules.register.routes import FileOut
from app.modules.texts.segment import segment_pages

router = APIRouter(prefix="/api/v1", tags=["intake"])
writer = Depends(require_roles("developer", "superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))


class OcrProblemOut(BaseModel):
    page_id: uuid.UUID
    page_number: int
    # "failed", or "queued" for a job that waits for a new attempt.
    status: str
    error: str | None


class IntakeFileOut(FileOut):
    # Only the list of the files fills this field.
    ocr_problems: list[OcrProblemOut] = []
    # An OCR job of the file waits or runs. Only the list of the files fills this field.
    ocr_active: bool = False
    intake_status: str
    intake_error: str | None
    kind: str | None
    page_count: int | None


class PageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    number: int
    width: int
    height: int
    text_source: str


class ParsedPassageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ref: str
    chapter: int | None
    verse: int | None
    padas: list[str]
    page_number: int | None


class ParseIssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    line: int
    code: str
    text: str


class PreviewOut(BaseModel):
    kind: str
    passages: list[ParsedPassageOut]
    issues: list[ParseIssueOut]
    ocr_pages: list[int]


class RangeOut(BaseModel):
    passages: list[ParsedPassageOut]
    issues: list[ParseIssueOut]


class ImportParsedIn(BaseModel):
    area: Area
    refs: list[str] = Field(min_length=1)


def _get_file(session: Session, file_id: uuid.UUID) -> SourceFile:
    file = session.get(SourceFile, file_id)
    if file is None:
        raise AppError(404, "not_found", "The file does not exist.")
    return file


@router.get("/files", response_model=list[IntakeFileOut])
def list_files(
    edition: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> list[IntakeFileOut]:
    if session.get(Edition, edition) is None:
        raise AppError(404, "not_found", "The edition does not exist.")
    query = select(SourceFile).where(SourceFile.edition_id == edition)
    query = query.order_by(SourceFile.created_at, SourceFile.id)
    files = [IntakeFileOut.model_validate(file) for file in session.execute(query).scalars()]
    by_id = {file.id: file for file in files}
    for page, job in problem_pages(session, list(by_id)):
        by_id[page.file_id].ocr_problems.append(
            OcrProblemOut(
                page_id=page.id, page_number=page.number, status=job.status, error=job.error
            )
        )
    for file_id in active_files(session, list(by_id)):
        by_id[file_id].ocr_active = True
    return files


class PageDetailOut(BaseModel):
    """The data of one page for the page text editor."""

    id: uuid.UUID
    number: int
    file_name: str
    text_layer: str | None
    has_clean_image: bool


@router.get("/pages/{page_id}", response_model=PageDetailOut)
def get_page(
    page_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> PageDetailOut:
    page = session.get(Page, page_id)
    if page is None:
        raise AppError(404, "not_found", "The page does not exist.")
    return PageDetailOut(
        id=page.id,
        number=page.number,
        file_name=_get_file(session, page.file_id).file_name,
        text_layer=page.text_layer,
        has_clean_image=page.clean_image_path is not None,
    )


@router.get("/files/{file_id}/pages", response_model=list[PageOut])
def list_pages(
    file_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> list[Page]:
    file = _get_file(session, file_id)
    query = select(Page).where(Page.file_id == file.id).order_by(Page.number)
    return list(session.execute(query).scalars())


@router.get("/files/{file_id}/parse", response_model=PreviewOut)
def parse_preview(
    file_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> PreviewOut:
    preview = service.parse_file(session, _get_file(session, file_id))
    return PreviewOut.model_validate(
        {
            "kind": preview.kind,
            "passages": preview.result.passages,
            "issues": preview.result.issues,
            "ocr_pages": preview.ocr_pages,
        }
    )


@router.get("/files/{file_id}/passages", response_model=RangeOut)
def range_preview(
    file_id: uuid.UUID,
    page_from: Annotated[int, Query(ge=1, le=service.MAX_PAGES)],
    page_to: Annotated[int, Query(ge=1, le=service.MAX_PAGES)],
    actor: User = staff,
    session: Session = DB_SESSION,
) -> RangeOut:
    """Show the verses that POST /files/{file_id}/passages can import from these pages."""
    result = segment_pages(session, file_id, page_from, page_to)
    return RangeOut.model_validate(result, from_attributes=True)


@router.post("/files/{file_id}/import-parsed", response_model=None)
def import_parsed(
    file_id: uuid.UUID,
    body: ImportParsedIn,
    actor: User = writer,
    session: Session = DB_SESSION,
) -> dict[str, int]:
    held = {role for role, _ in user_roles(session, actor)}
    role = "superadmin" if "superadmin" in held else "developer"
    file = _get_file(session, file_id)
    count = service.import_parsed(session, file, body.area, body.refs, actor, role)
    return {"passages": count}


@router.post("/files/{file_id}/intake", status_code=202, response_model=IntakeFileOut)
def run_again(
    file_id: uuid.UUID, actor: User = writer, session: Session = DB_SESSION
) -> SourceFile:
    file = _get_file(session, file_id)
    before = {"intake_status": file.intake_status, "intake_error": file.intake_error}
    job = service.start_intake(session, file)
    held = {role for role, _ in user_roles(session, actor)}
    record(
        session,
        actor_id=actor.id,
        actor_role="superadmin" if "superadmin" in held else "developer",
        action="intake.start",
        target_type="file",
        target_id=str(file.id),
        before=before,
        after={"intake_status": file.intake_status, "job_id": str(job.id)},
    )
    return file


@router.get("/pages/{page_id}/image", response_class=FileResponse)
def page_image(
    page_id: uuid.UUID,
    variant: Literal["original", "clean"] = "original",
    actor: User = staff,
    session: Session = DB_SESSION,
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    page = session.get(Page, page_id)
    if page is None:
        raise AppError(404, "not_found", "The page does not exist.")
    stored = page.image_path if variant == "original" else page.clean_image_path
    path = None if stored is None else Path(settings.storage_dir) / stored
    if path is None or not path.is_file():
        raise AppError(404, "not_found", "The page image does not exist.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private"})
