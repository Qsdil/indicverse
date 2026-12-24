import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.modules.auth.deps import current_user, require_roles
from app.modules.auth.models import User
from app.modules.bin import service
from app.modules.bin.models import BinItem, Notification
from app.modules.knowledge.types import Storable
from app.modules.texts.importer import NoNul, Text

router = APIRouter(prefix="/api/v1/bin", tags=["bin"])
notifications_router = APIRouter(prefix="/api/v1/notifications", tags=["bin"])
developer = Depends(require_roles("developer", "superadmin"))
superadmin = Depends(require_roles("superadmin"))

ItemType = Literal["passage", "translation", "commentary"]
Reason = Annotated[Text, Field(max_length=2000), Storable]


class ReasonBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


class DeleteBody(ReasonBody):
    item_type: ItemType
    item_id: uuid.UUID
    impact_token: Annotated[NoNul, Field(max_length=64)]


class PurgeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The reference of the item. The person types it.
    confirm_code: Annotated[NoNul, Field(max_length=200)]
    lines_token: Annotated[NoNul, Field(max_length=64)]


class ImpactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rules: list[dict[str, Any]]
    links: list[str]
    summaries: list[dict[str, Any]]
    answers: int
    personal_rules: int
    drafts: int
    token: str


class BinOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_type: ItemType
    item_id: uuid.UUID
    ref: str
    area: str
    reason: str
    impact: dict[str, Any]
    deleted_by: uuid.UUID
    deleted_at: datetime
    restored_at: datetime | None
    restore_reason: str | None
    purged_at: datetime | None


class PurgeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    row: BinOut
    lost: list[str]
    remaining: list[str]
    removed_lines: int
    unclear: list[str]


class PurgeLinesOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    removed: list[str]
    unclear: list[str]
    token: str


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    data: dict[str, Any]
    created_at: datetime
    # None: the user did not read it.
    read_at: datetime | None


class ReadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[uuid.UUID] = Field(min_length=1, max_length=service.LIST_LIMIT)


@router.get("", response_model=list[BinOut])
def list_route(
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: User = developer,
    session: Session = DB_SESSION,
) -> list[BinItem]:
    return service.list_bin(session, offset)


@router.get("/impact/{item_type}/{item_id}", response_model=ImpactOut)
def impact_route(
    item_type: ItemType,
    item_id: uuid.UUID,
    actor: User = developer,
    session: Session = DB_SESSION,
) -> service.Impact:
    return service.impact(session, item_type, item_id)


@router.post("", status_code=201, response_model=BinOut)
def delete_route(
    body: DeleteBody, actor: User = developer, session: Session = DB_SESSION
) -> BinItem:
    return service.delete_item(session, actor=actor, **body.model_dump())


@router.post("/{bin_id}/restore", response_model=BinOut)
def restore_route(
    bin_id: uuid.UUID, body: ReasonBody, actor: User = developer, session: Session = DB_SESSION
) -> BinItem:
    return service.restore(session, bin_id, body.reason, actor)


@router.post("/{bin_id}/allow-import", response_model=BinOut)
def allow_import_route(
    bin_id: uuid.UUID, body: ReasonBody, actor: User = developer, session: Session = DB_SESSION
) -> BinItem:
    return service.allow_import(session, bin_id, body.reason, actor)


@router.get("/{bin_id}/purge-lines", response_model=PurgeLinesOut)
def purge_lines_route(
    bin_id: uuid.UUID, actor: User = superadmin, session: Session = DB_SESSION
) -> service.PurgeLines:
    return service.purge_lines(session, bin_id, actor)


@router.post("/{bin_id}/purge", response_model=PurgeOut)
def purge_route(
    bin_id: uuid.UUID, body: PurgeBody, actor: User = superadmin, session: Session = DB_SESSION
) -> service.Purged:
    return service.purge(session, bin_id, body.confirm_code, body.lines_token, actor)


@notifications_router.get("", response_model=list[NotificationOut])
def notifications_route(
    user: User = Depends(current_user), session: Session = DB_SESSION
) -> list[Notification]:
    return service.list_notifications(session, user)


@notifications_router.post("/read", response_model=list[NotificationOut])
def read_route(
    body: ReadBody, user: User = Depends(current_user), session: Session = DB_SESSION
) -> list[Notification]:
    """Mark some notifications as read. The answer is the new list."""
    service.read_notifications(session, user, body.ids)
    return service.list_notifications(session, user)
