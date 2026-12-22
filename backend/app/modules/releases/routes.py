import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.modules.auth.deps import require_roles
from app.modules.auth.models import User
from app.modules.releases import service

router = APIRouter(prefix="/api/v1/releases", tags=["releases"])
superadmin = Depends(require_roles("superadmin"))


class ItemRef(BaseModel):
    type: Literal["passage", "translation", "commentary", "node", "link"]
    item_id: uuid.UUID
    version: int


class ReleaseBody(BaseModel):
    items: list[ItemRef] = Field(min_length=1)
    note: str | None = Field(default=None, max_length=2000)


@router.get("", response_model=None)
def list_route(actor: User = superadmin, session: Session = DB_SESSION) -> list[dict[str, Any]]:
    return service.list_releases(session)


@router.get("/candidates", response_model=None)
def candidates_route(
    actor: User = superadmin, session: Session = DB_SESSION
) -> list[dict[str, Any]]:
    return service.list_candidates(session)


@router.post("", status_code=201, response_model=None)
def create_route(
    body: ReleaseBody, actor: User = superadmin, session: Session = DB_SESSION
) -> dict[str, Any]:
    refs = [(item.type, item.item_id, item.version) for item in body.items]
    release = service.create_release(session, refs, actor, body.note)
    return service.present(release, actor.display_name)
