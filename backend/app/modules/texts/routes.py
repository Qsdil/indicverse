import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.modules.auth.deps import require_roles, user_roles
from app.modules.auth.models import Area, User
from app.modules.intake.service import MAX_PAGES
from app.modules.quote.ratelimit import check_rate, client_key, rate_limited_response
from app.modules.texts import importer, page_text, reading, segment, service
from app.modules.texts.importer import NoNul, Padas
from app.modules.texts.models import Passage, TextOrigin, TextStatus, TextVersion

router = APIRouter(prefix="/api/v1", tags=["texts"])
writer = Depends(require_roles("developer", "superadmin"))
editor = Depends(require_roles("reviewer", "expert", "superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))

# The same limit as the raw text of the quote check.
MAX_PAGE_TEXT = 10_000


class PassageEdit(BaseModel):
    padas: Padas
    reason: str | None = None


class PassageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_id: uuid.UUID
    edition_id: uuid.UUID
    ref: str
    chapter: int | None
    verse: int | None
    padas: list[str]
    text_dev: str
    iast: str
    status: str
    version: int


class PassageVersionOut(PassageOut):
    """One version, with its reason, its release date, and its last approve or reject decision."""

    created_at: datetime
    change_reason: str | None
    released_at: datetime | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None


def _role(session: Session, user: User, order: tuple[str, ...]) -> str:
    held = {role for role, _ in user_roles(session, user)}
    return next(role for role in order if role in held)


@router.post("/texts/import", response_model=None)
def import_route(
    data: dict[str, Any], actor: User = writer, session: Session = DB_SESSION
) -> dict[str, int]:
    role = _role(session, actor, ("superadmin", "developer"))
    result = importer.import_texts(session, data, actor, role)
    return {
        "passages": result.passages,
        "translations": result.translations,
        "commentaries": result.commentaries,
    }


@router.get("/passages", response_model=list[PassageOut])
def list_passages(
    edition: str | None = None,
    status: TextStatus | None = None,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> list[Passage]:
    return service.list_passages(session, edition, status)


@router.get("/passages/{item_id}/versions", response_model=list[PassageVersionOut])
def passage_versions(
    item_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> list[PassageVersionOut]:
    result = []
    for row, released_at, decision in service.list_versions(session, item_id):
        version = PassageVersionOut.model_validate(row)
        version.released_at = released_at
        if decision is not None:
            version.decided_at = decision.at
            version.decision_note = decision.note
        result.append(version)
    return result


@router.put("/passages/{item_id}", response_model=PassageOut)
def edit_route(
    item_id: uuid.UUID,
    body: PassageEdit,
    actor: User = editor,
    session: Session = DB_SESSION,
) -> Passage:
    role = _role(session, actor, ("superadmin", "expert", "reviewer"))
    return service.edit_passage(session, item_id, body.padas, actor, role, body.reason)


class PageTextBody(BaseModel):
    """The text can be empty, because a book has blank pages."""

    text: Annotated[NoNul, Field(max_length=MAX_PAGE_TEXT)]
    origin: TextOrigin
    # The version that the user changed. It is null only if the page has no version.
    base_version: int | None
    reason: Annotated[NoNul, Field(max_length=2000)] | None = None


class PageTextOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_id: uuid.UUID
    page_id: uuid.UUID
    version: int
    text: str
    # It is "edited" if the text was not equal to the source that the client gave.
    origin: TextOrigin
    status: TextStatus
    created_by: uuid.UUID
    created_at: datetime
    reason: str | None


@router.get("/pages/{page_id}/text", response_model=list[PageTextOut])
def page_text_versions(
    page_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> list[TextVersion]:
    return page_text.list_page_versions(session, page_id)


@router.put("/pages/{page_id}/text", response_model=PageTextOut)
def save_page_text(
    page_id: uuid.UUID,
    body: PageTextBody,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> TextVersion:
    return page_text.save_page_text(
        session,
        page_id,
        text=body.text,
        origin=body.origin,
        base_version=body.base_version,
        actor=actor,
        reason=body.reason,
    )


PageNumber = Annotated[int, Field(ge=1, le=MAX_PAGES)]


class SegmentBody(BaseModel):
    page_from: PageNumber
    page_to: PageNumber
    area: Area
    refs: list[str] = Field(min_length=1)


class SegmentIssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    # The number of the line in the text of all the pages of the range.
    line: int
    code: str
    text: str


class SegmentOut(BaseModel):
    """The number of new passages, and all the issues that the parser found in the range."""

    passages: int
    issues: list[SegmentIssueOut]


@router.post("/files/{file_id}/passages", response_model=SegmentOut)
def import_segment(
    file_id: uuid.UUID,
    body: SegmentBody,
    actor: User = writer,
    session: Session = DB_SESSION,
) -> SegmentOut:
    role = _role(session, actor, ("superadmin", "developer"))
    count, result = segment.import_segment(
        session, file_id, body.page_from, body.page_to, body.area, body.refs, actor, role
    )
    return SegmentOut.model_validate({"passages": count, "issues": result.issues})


class ReadingNote(BaseModel):
    """The fields that a translation and a commentary have."""

    model_config = ConfigDict(from_attributes=True)

    item_id: uuid.UUID
    language: str
    text: str
    status: TextStatus
    version: int


class ReadingTranslation(ReadingNote):
    translator: str


class ReadingCommentary(ReadingNote):
    commentator: str
    school: str


class ReadingPage(BaseModel):
    id: uuid.UUID
    number: int


class ReadingItem(PassageOut):
    translations: list[ReadingTranslation] = []
    commentaries: list[ReadingCommentary] = []
    pages: list[ReadingPage] = []


class ReadingOut(BaseModel):
    items: list[ReadingItem]
    # The value of `after` for the next page. It is null on the last page.
    next: str | None


@router.get("/reading/{edition_code}", response_model=ReadingOut)
def read_edition(
    edition_code: str,
    chapter: Annotated[int | None, Query(ge=0, le=reading.MAX_INTEGER)] = None,
    verse: Annotated[int | None, Query(ge=0, le=reading.MAX_INTEGER)] = None,
    after: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> ReadingOut:
    part = reading.read_edition(session, edition_code, chapter, verse, after, limit)
    items = []
    for passage in part.passages:
        item = ReadingItem.model_validate(passage)
        item.translations = [
            ReadingTranslation.model_validate(row) for row in part.translations[passage.item_id]
        ]
        item.commentaries = [
            ReadingCommentary.model_validate(row) for row in part.commentaries[passage.item_id]
        ]
        item.pages = [
            ReadingPage(id=page_id, number=number)
            for page_id, number in part.pages[passage.item_id]
        ]
        items.append(item)
    return ReadingOut(items=items, next=part.next)


@router.get("/public/page-images/{page_id}", response_class=FileResponse, response_model=None)
def public_page_image(
    page_id: str, request: Request, session: Session = DB_SESSION
) -> FileResponse | JSONResponse:
    """Give the original image of a page to the public. All the refused cases have one answer."""
    # The default values of check_rate are the public limit.
    if not check_rate("page-image:" + client_key(request)):
        return rate_limited_response()
    path = reading.public_page_image(session, page_id)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})
