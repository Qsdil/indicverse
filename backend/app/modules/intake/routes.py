import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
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
from app.modules.register.models import Edition, SourceFile
from app.modules.register.routes import FileOut

router = APIRouter(prefix="/api/v1", tags=["intake"])
writer = Depends(require_roles("developer", "superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))


class IntakeFileOut(FileOut):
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
) -> list[SourceFile]:
    if session.get(Edition, edition) is None:
        raise AppError(404, "not_found", "The edition does not exist.")
    query = select(SourceFile).where(SourceFile.edition_id == edition)
    return list(session.execute(query.order_by(SourceFile.created_at, SourceFile.id)).scalars())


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
