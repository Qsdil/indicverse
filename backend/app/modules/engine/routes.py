"""The Ask routes for a user, and the switch of an answer path for a superadmin."""

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DB_SESSION, ask_slot
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import current_user, require_roles
from app.modules.auth.models import User
from app.modules.engine import run
from app.modules.engine.answers import Answer, get_answer
from app.modules.engine.models import AnswerPath
from app.modules.engine.run import Asked, Problem, run_engine
from app.modules.engine.select import MAX_QUERY
from app.modules.engine.situation import Facts, Language, get_situation, good_facts, known_facts
from app.modules.knowledge.types import Storable
from app.modules.llm.client import LlmClient, get_llm
from app.modules.quote.ratelimit import check_rate, rate_limited_response
from app.modules.search.embed import Embedder, get_embedder
from app.modules.texts.importer import Text

router = APIRouter(prefix="/api/v1", tags=["engine"])

USER_LIMIT = 10
WINDOW_SECONDS = 60
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")
_LATIN = re.compile(r"[A-Za-z]")
# The slot for an answer comes before the slot and the connection of get_session.
_SLOT = [Depends(ask_slot, scope="function")]


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[Text, Field(max_length=MAX_QUERY), Storable]
    # Without it, most letters of the query give the language.
    language: Language | None = None


class SwitchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    reason: Annotated[Text, Field(max_length=2000), Storable]


class SwitchOut(BaseModel):
    name: str
    enabled: bool


def _language_of(query: str) -> Language:
    """Give the language of most letters. An English query can have one Sanskrit word."""
    hindi = len(_DEVANAGARI.findall(query))
    return "hi" if hindi > len(_LATIN.findall(query)) else "en"


def _limited(user: User) -> JSONResponse | None:
    """Count the request. The two routes of a question share the limit of the user."""
    if check_rate(f"ask:user:{user.id}", limit=USER_LIMIT, window_seconds=WINDOW_SECONDS):
        return None
    # Return the response. A raised error would roll back the request.
    return rate_limited_response(WINDOW_SECONDS)


def _check_path(answer: Answer) -> None:
    if answer.verdict == "path_off":
        raise AppError(503, "path_off", answer.message or "", {"support": answer.support})


@router.post("/ask", response_model=Asked, dependencies=_SLOT)
def ask_route(
    body: AskIn,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
    llm: LlmClient = Depends(get_llm),
    embedder: Embedder = Depends(get_embedder),
) -> Any:
    limited = _limited(user)
    if limited is not None:
        return limited
    language = body.language or _language_of(body.query)
    asked = run.ask(session, body.query, language, user, llm=llm, embedder=embedder)
    if asked.answer is not None:
        _check_path(asked.answer)
    return asked


@router.post("/ask/{situation_id}/facts", response_model=Answer, dependencies=_SLOT)
def facts_route(
    situation_id: uuid.UUID,
    body: Facts,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
    llm: LlmClient = Depends(get_llm),
    embedder: Embedder = Depends(get_embedder),
) -> Any:
    """Confirm the facts, and run the engine. Only the facts of this request are confirmed."""
    limited = _limited(user)
    if limited is not None:
        return limited
    row = get_situation(session, situation_id, user_id=user.id)
    facts = good_facts(dict(body), body.values, known_facts(session, user.id))
    language: Language = "hi" if row.language == "hi" else "en"
    problem = Problem(row.query, language, facts, row.id)
    answer = run_engine(session, problem, user, llm=llm, embedder=embedder, store=True)
    _check_path(answer)
    # The application does not keep an unsafe text.
    if answer.verdict != "blocked":
        row.facts = facts.model_dump()
        row.confirmed = True
    return answer


@router.get("/answers/{answer_id}", response_model=Answer)
def answer_route(
    answer_id: uuid.UUID,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
) -> Answer:
    answer = get_answer(session, answer_id, user_id=user.id)
    _check_path(answer)
    return answer


@router.put("/answer-paths/{name}", response_model=SwitchOut)
def switch_route(
    name: str,
    body: SwitchIn,
    actor: User = Depends(require_roles("superadmin")),
    session: Session = DB_SESSION,
) -> AnswerPath:
    row = session.execute(
        select(AnswerPath).where(AnswerPath.name == name).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise AppError(404, "not_found", "The answer path does not exist.")
    before = {"enabled": row.enabled}
    row.enabled = body.enabled
    row.updated_by = actor.id
    row.updated_at = datetime.now(UTC)
    record(
        session,
        actor_id=actor.id,
        actor_role="superadmin",
        action="answer_path.change",
        target_type="answer_path",
        target_id=name,
        reason=body.reason,
        before=before,
        after={"enabled": body.enabled},
    )
    return row
