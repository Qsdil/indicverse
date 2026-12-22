import uuid
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.errors import AppError
from app.modules.auth.deps import require_roles
from app.modules.auth.models import User
from app.modules.texts.models import Passage
from app.modules.words.analyzer import get_analyzer

router = APIRouter(prefix="/api/v1", tags=["words"])
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))

MAX_QUERY = 200


def _forms(session: Session, text: str) -> list[dict[str, Any]]:
    return [asdict(form) for form in get_analyzer(session).analyze(text)]


@router.get("/words", response_model=None)
def look_up(
    q: Annotated[str, Query(min_length=1, max_length=MAX_QUERY)],
    actor: User = staff,
    session: Session = DB_SESSION,
) -> list[dict[str, Any]]:
    if "\x00" in q:
        raise AppError(422, "invalid_query", "The query has a NUL character.")
    return _forms(session, q)


@router.get("/passages/{item_id}/words", response_model=None)
def passage_words(
    item_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> list[dict[str, Any]]:
    text = session.execute(
        select(Passage.text_dev)
        .where(Passage.item_id == item_id)
        .order_by(Passage.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if text is None:
        raise AppError(404, "not_found", "The passage does not exist.")
    return _forms(session, text)
