import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db import get_session
from app.modules.auth.deps import require_roles, user_roles
from app.modules.auth.models import User
from app.modules.texts import importer, service
from app.modules.texts.importer import Padas
from app.modules.texts.models import Passage

router = APIRouter(prefix="/api/v1", tags=["texts"])
writer = Depends(require_roles("developer", "superadmin"))
editor = Depends(require_roles("reviewer", "expert", "superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))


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
    data: dict[str, Any], actor: User = writer, session: Session = Depends(get_session)
) -> dict[str, int]:
    role = _role(session, actor, ("superadmin", "developer"))
    result = importer.import_texts(session, data, actor, role)
    return {"passages": result.passages, "translations": result.translations}


@router.get("/passages", response_model=list[PassageOut])
def list_passages(
    edition: str | None = None,
    status: str | None = None,
    actor: User = staff,
    session: Session = Depends(get_session),
) -> list[Passage]:
    return service.list_passages(session, edition, status)


@router.get("/passages/{item_id}/versions", response_model=list[PassageVersionOut])
def passage_versions(
    item_id: uuid.UUID, actor: User = staff, session: Session = Depends(get_session)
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
    session: Session = Depends(get_session),
) -> Passage:
    role = _role(session, actor, ("superadmin", "expert", "reviewer"))
    return service.edit_passage(session, item_id, body.padas, actor, role, body.reason)
