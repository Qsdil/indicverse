import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.modules.auth.deps import require_roles
from app.modules.auth.models import User
from app.modules.review import service

router = APIRouter(prefix="/api/v1/review", tags=["review"])
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))


class DecisionBody(BaseModel):
    decision: Literal["approve", "reject", "add_detail", "ask_expert"]
    note: str | None = Field(default=None, max_length=2000)


@router.get("", response_model=None)
def list_route(
    status: str | None = None,
    area: str | None = None,
    actor: User = staff,
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    return service.list_items(session, status, area)


@router.get("/{review_item_id}", response_model=None)
def get_route(
    review_item_id: uuid.UUID, actor: User = staff, session: Session = Depends(get_session)
) -> dict[str, Any]:
    return service.get_item(session, review_item_id)


@router.post("/{review_item_id}/decision", response_model=None)
def decision_route(
    review_item_id: uuid.UUID,
    body: DecisionBody,
    actor: User = staff,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    item = service.decide(session, review_item_id, actor, body.decision, body.note)
    return service.present(session, item)
