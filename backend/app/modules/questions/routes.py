"""The everyday questions of a rule. The decision uses the routes of the review queue."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.modules.auth.deps import require_roles
from app.modules.auth.models import User
from app.modules.knowledge.types import Storable
from app.modules.questions import service
from app.modules.search.embed import Embedder, get_embedder
from app.modules.texts.importer import Text

router = APIRouter(prefix="/api/v1/knowledge", tags=["questions"])
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: service.Language
    text: Annotated[Text, Field(max_length=service.MAX_LENGTH), Storable]


class QuestionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The version that the person changed. Null: the rule has no questions.
    base_version: int | None
    questions: Annotated[list[QuestionIn], Field(max_length=service.MAX_QUESTIONS)]


class QuestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    language: service.Language
    text: str
    # A question is never a text of a source.
    label: Literal["INFERENCE"] = "INFERENCE"


class QuestionsOut(BaseModel):
    code: str
    item_id: uuid.UUID
    # The active version of the rule.
    rule_version: int
    rule_label: str
    # The newest version of the questions. These fields are null if the rule has none.
    version: int | None
    status: Literal["draft", "approved", "rejected", "replaced"] | None
    # The questions are for a different version of the rule, so the search does not use them.
    stale: bool
    # The version that the search uses. An open newer version does not stop it.
    used_version: int | None
    # Null: a person wrote the questions, or they come from the last version.
    model: str | None
    created_by: uuid.UUID | None
    review_item_id: uuid.UUID | None
    review_status: str | None
    questions: list[QuestionOut]


@router.get("/{code}/questions", response_model=QuestionsOut)
def questions_route(
    code: str, actor: User = staff, session: Session = DB_SESSION
) -> dict[str, Any]:
    return service.show(session, code)


@router.put("/{code}/questions", response_model=QuestionsOut)
def save_route(
    code: str,
    body: QuestionsIn,
    actor: User = staff,
    session: Session = DB_SESSION,
    embedder: Embedder = Depends(get_embedder),
) -> dict[str, Any]:
    asked = [service.Question(each.language, each.text.strip()) for each in body.questions]
    service.save_questions(session, code, actor, asked, body.base_version, embedder=embedder)
    return service.show(session, code)
