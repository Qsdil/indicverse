import re
import uuid
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, Response, UploadFile
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import DB_SESSION
from app.errors import AppError
from app.modules.auth.deps import require_roles, user_roles
from app.modules.auth.models import Area, User
from app.modules.register import service
from app.modules.register.models import NOT_STATED, Edition, Source, SourceFile

router = APIRouter(prefix="/api/v1", tags=["register"])


class SizeGuardRoute(APIRoute):
    """Check Content-Length before FastAPI reads and spools the multipart body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            length = request.headers.get("content-length")
            if length is None or not re.fullmatch("[0-9]+", length):
                raise AppError(411, "length_required", "The Content-Length header is necessary.")
            # Python cannot read a number with thousands of digits.
            if len(length) > 18 or int(length) > service.MAX_FILE_BYTES + BODY_MARGIN:
                raise AppError(413, "file_too_large", "The file is too large.")
            return await handler(request)

        return guarded


upload_router = APIRouter(prefix="/api/v1", tags=["register"], route_class=SizeGuardRoute)
BODY_MARGIN = 1024 * 1024
writer = Depends(require_roles("developer", "superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))

Period = Literal["ancient", "medieval", "modern"]
Rights = Literal["public_domain", "licensed", "permission", "unknown"]
Tag = Literal[
    "shruti",
    "vedanga",
    "upanga",
    "upaveda",
    "itihasa",
    "darshana",
    "agama_tantra",
    "stotra_kavya_niti",
    "kala",
    "regional",
    "other_traditions",
    "unplaced",
]


class SourceIn(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    title_en: str = Field(min_length=1)
    title_iast: str = NOT_STATED
    title_dev: str = NOT_STATED
    title_hi: str = NOT_STATED
    aliases: list[str] = []
    author: str = NOT_STATED
    tradition_tags: list[Tag] = []
    period: Period
    language: str = NOT_STATED
    script: str = NOT_STATED
    area: Area


class SourceOut(SourceIn):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID


class EditionIn(BaseModel):
    source_id: uuid.UUID
    code: str = Field(min_length=1, max_length=50)
    title: str = Field(min_length=1)
    editor: str = NOT_STATED
    publisher: str = NOT_STATED
    year: int | None = None
    rights_status: Rights = "unknown"
    show_page_images: bool = False
    licence_note: str = NOT_STATED


class EditionOut(EditionIn):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    edition_id: uuid.UUID
    file_name: str
    sha256: str
    mime: str
    size: int
    created_at: datetime


def _role(session: Session, user: User) -> str:
    held = {role for role, _ in user_roles(session, user)}
    return "superadmin" if "superadmin" in held else "developer"


@router.post("/sources", status_code=201, response_model=SourceOut)
def add_source(body: SourceIn, actor: User = writer, session: Session = DB_SESSION) -> Source:
    return service.create_source(session, actor, _role(session, actor), body.model_dump())


@router.get("/sources", response_model=list[SourceOut])
def list_sources(actor: User = staff, session: Session = DB_SESSION) -> list[Source]:
    return list(session.execute(select(Source).order_by(Source.code)).scalars())


@router.post("/editions", status_code=201, response_model=EditionOut)
def add_edition(body: EditionIn, actor: User = writer, session: Session = DB_SESSION) -> Edition:
    return service.create_edition(session, actor, _role(session, actor), body.model_dump())


@router.get("/editions", response_model=list[EditionOut])
def list_editions(actor: User = staff, session: Session = DB_SESSION) -> list[Edition]:
    return list(session.execute(select(Edition).order_by(Edition.code)).scalars())


def _get_edition(session: Session, edition_id: uuid.UUID) -> Edition:
    edition = session.get(Edition, edition_id)
    if edition is None:
        raise AppError(404, "not_found", "The edition does not exist.")
    return edition


@router.get("/editions/{edition_id}/files", response_model=list[FileOut])
def list_files(
    edition_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> list[SourceFile]:
    edition = _get_edition(session, edition_id)
    query = select(SourceFile).where(SourceFile.edition_id == edition.id)
    return list(session.execute(query.order_by(SourceFile.created_at, SourceFile.id)).scalars())


@upload_router.post("/editions/{edition_id}/files", status_code=201, response_model=FileOut)
def upload_file(
    edition_id: uuid.UUID,
    file: UploadFile,
    actor: User = writer,
    session: Session = DB_SESSION,
    settings: Settings = Depends(get_settings),
) -> SourceFile:
    edition = _get_edition(session, edition_id)
    return service.add_file(
        session,
        actor,
        _role(session, actor),
        edition,
        stream=file.file,
        file_name=service.clean_file_name(file.filename),
        mime=file.content_type,
        storage_dir=settings.storage_dir,
    )
