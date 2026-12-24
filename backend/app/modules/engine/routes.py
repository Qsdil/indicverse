"""The Ask routes for a user, and the switch of an answer path for a superadmin."""

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db import DB_SESSION, ask_slot
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import current_user, require_roles
from app.modules.auth.models import Area, User
from app.modules.engine import run
from app.modules.engine.answers import Answer, get_answer
from app.modules.engine.models import AnswerPath, AreaSetting, StoredAnswer
from app.modules.engine.run import Asked, Problem, run_engine
from app.modules.engine.select import MAX_QUERY
from app.modules.engine.situation import Facts, Language, get_situation, good_facts, known_facts
from app.modules.knowledge.types import Storable
from app.modules.llm.client import LlmClient, get_llm
from app.modules.quote.ratelimit import check_rate, rate_limited_response
from app.modules.releases.models import Release
from app.modules.search.embed import Embedder, get_embedder
from app.modules.testing.models import CaseSet, SetRun
from app.modules.testing.runner import newest_set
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


class AreaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public: bool
    reason: Annotated[Text, Field(max_length=2000), Storable]
    # Necessary to open the area: a passed run of an engine set for this area.
    test_run_id: uuid.UUID | None = None


class AreaOut(BaseModel):
    area: Area
    public: bool
    test_run_id: uuid.UUID | None


def _language_of(query: str) -> Language:
    """Give the language of most letters. An English query can have one Sanskrit word."""
    hindi = len(_DEVANAGARI.findall(query))
    return "hi" if hindi > len(_LATIN.findall(query)) else "en"


def limited(user: User) -> JSONResponse | None:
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
    refused = limited(user)
    if refused is not None:
        return refused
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
    refused = limited(user)
    if refused is not None:
        return refused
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
    elif not row.confirmed:
        # No answer uses this query, so do not keep it (Ruling K95). The blocked answer has no text
        # of the user. It stays, so remove its link first.
        kept = update(StoredAnswer).where(StoredAnswer.situation_id == row.id)
        session.execute(kept.values(situation_id=None))
        session.delete(row)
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


def _check_run(session: Session, run_id: uuid.UUID | None, area: str) -> None:
    """Raise AppError if the run does not show that the rules of the area work."""
    found = session.execute(
        select(SetRun, CaseSet)
        .join(CaseSet, CaseSet.id == SetRun.set_id)
        .where(
            SetRun.id == run_id,
            SetRun.status == "passed",
            SetRun.path == run.ENGINE,
            CaseSet.kind == "engine",
        )
    ).one_or_none()
    # The run counts the good cases in which a rule of the area applied.
    if found is None or not found.SetRun.metrics["areas"].get(area):
        message = "Give the id of a passed run of an engine set for this area."
        raise AppError(409, "no_passed_run", message)
    # An old run does not show that the present cases and the present rules pass (Ruling K50).
    newest = newest_set(session, found.CaseSet.name)
    if newest is None or newest.id != found.CaseSet.id:
        message = "A newer version of the test set exists. Run it, and give the id of that run."
        raise AppError(409, "run_out_of_date", message)
    runs = select(SetRun.id).where(SetRun.set_id == newest.id, SetRun.path == run.ENGINE)
    last_run = session.execute(runs.order_by(SetRun.created_at.desc()).limit(1)).scalar_one()
    if last_run != run_id:
        message = "A newer run of this test set exists. Give the id of that run."
        raise AppError(409, "run_out_of_date", message)
    last_release = session.execute(select(func.max(Release.at))).scalar_one()
    if last_release is not None and found.SetRun.created_at <= last_release:
        message = "The run did not start after the last release. Run the test set again."
        raise AppError(409, "run_out_of_date", message)


@router.put("/areas/{area}", response_model=AreaOut)
def area_route(
    area: Area,
    body: AreaIn,
    actor: User = Depends(require_roles("superadmin")),
    session: Session = DB_SESSION,
) -> AreaSetting:
    """Open or close an area for the answers. To open it, a passed run is necessary (K6)."""
    row = session.execute(
        select(AreaSetting).where(AreaSetting.area == area).with_for_update()
    ).scalar_one()
    if body.public:
        _check_run(session, body.test_run_id, area)

    def state() -> dict[str, Any]:
        return {
            "public": row.public,
            "test_run_id": str(row.test_run_id) if row.test_run_id else None,
        }

    before = state()
    row.public = body.public
    row.test_run_id = body.test_run_id if body.public else None
    row.updated_by = actor.id
    row.updated_at = datetime.now(UTC)
    record(
        session,
        actor_id=actor.id,
        actor_role="superadmin",
        action="area.change",
        target_type="area",
        target_id=area,
        reason=body.reason,
        before=before,
        after=state(),
    )
    return row
