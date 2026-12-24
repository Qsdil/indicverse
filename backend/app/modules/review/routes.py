import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.modules.auth.deps import require_roles
from app.modules.auth.models import Area, User
from app.modules.knowledge.types import Storable
from app.modules.review import service
from app.modules.review.models import ItemType, ReviewStatus
from app.modules.texts.importer import Text

router = APIRouter(prefix="/api/v1/review", tags=["review"])
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))


class DecisionBody(BaseModel):
    decision: Literal["approve", "reject", "add_detail", "ask_expert"]
    note: str | None = Field(default=None, max_length=2000)


class JudgementBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    judgement: Annotated[Text, Field(max_length=2000), Storable]


@router.get("", response_model=None)
def list_route(
    status: ReviewStatus | None = None,
    area: Area | None = None,
    item_type: ItemType | None = None,
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: User = staff,
    session: Session = DB_SESSION,
) -> list[dict[str, Any]]:
    return service.list_items(session, status, area, item_type, offset, actor)


@router.get("/counts", response_model=None)
def counts_route(actor: User = staff, session: Session = DB_SESSION) -> dict[str, dict[str, int]]:
    return service.count_items(session)


@router.get("/{review_item_id}", response_model=None)
def get_route(
    review_item_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> dict[str, Any]:
    return service.get_item(session, review_item_id, actor)


@router.post("/{review_item_id}/judgement", response_model=None)
def judgement_route(
    review_item_id: uuid.UUID,
    body: JudgementBody,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    """Record what the sources say. Then the answer has the text of the item."""
    item = service.judge(session, review_item_id, actor, body.judgement)
    return service.present(session, item, actor)


@router.post("/{review_item_id}/decision", response_model=None)
def decision_route(
    review_item_id: uuid.UUID,
    body: DecisionBody,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    service.check_judged(session, review_item_id, actor)
    item = service.decide(session, review_item_id, actor, body.decision, body.note)
    return service.present(session, item, actor)
