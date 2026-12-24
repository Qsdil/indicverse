"""The routes of the Rule Forge. Each user can make drafts. The service decides who sees them."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.db import DB_SESSION, ask_slot
from app.modules.auth.deps import require_roles
from app.modules.auth.models import Area, User
from app.modules.engine.routes import limited
from app.modules.engine.run import SafetyFlag, safety_flags
from app.modules.forge import service
from app.modules.forge.models import Connection, ForgeDraft, LlmStep, State
from app.modules.knowledge.models import Library
from app.modules.knowledge.types import Storable
from app.modules.llm.client import LlmClient, get_llm
from app.modules.search.embed import Embedder, get_embedder
from app.modules.texts.importer import NoNul, Text

router = APIRouter(prefix="/api/v1/forge", tags=["forge"])
any_user = Depends(require_roles("reader", "reviewer", "expert", "developer", "superadmin"))
expert_only = Depends(require_roles("expert"))
# The slot for the LLM comes before the slot and the connection of get_session.
_SLOT = [Depends(ask_slot, scope="function")]

Label = Annotated[Text, Field(max_length=service.MAX_LABEL), Storable]
Note = Annotated[Text, Field(max_length=2000), Storable]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartBody(_Body):
    passage_item_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    area: Area
    # Without it, the references of the passages give the label.
    label: Label | None = None


class EditBody(_Body):
    """The parts to change. A part that is null or not there does not change."""

    # The revision that the page read. A different one gives 409 `stale_version`.
    revision: int
    label: Label | None = None
    connection: Connection | None = None
    claims: Annotated[list[dict[str, Any]], Field(max_length=50)] | None = None
    # The form of RuleData. The service examines it.
    rule: dict[str, Any] | None = None
    doubts: Annotated[list[Note], Field(max_length=50)] | None = None
    counter_cases: Annotated[list[Note], Field(max_length=50)] | None = None


class QuestionsBody(_Body):
    questions: list[Note] = Field(min_length=1, max_length=20)


class JudgementBody(_Body):
    judgement: Note


class ExpertBody(_Body):
    approve: bool
    note: Note | None = None
    # The revision that the expert read.
    revision: int


class DecisionBody(_Body):
    choice: service.Choice
    # Only `store` needs a library.
    library: Library | None = None

    @model_validator(mode="after")
    def _store_needs_a_library(self) -> "DecisionBody":
        if (self.choice == "store") != (self.library is not None):
            raise ValueError("Give a library only for the choice store.")
        return self


class LlmStepOut(BaseModel):
    step: LlmStep
    since: datetime


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    state: State
    # Before the judgement of an expert, the text of the draft does not show: the label, the
    # connection, the rule, and the note are null, and the lists are empty.
    label: str | None
    area: Area
    passage_item_ids: list[uuid.UUID]
    connection: Connection | None
    claims: list[dict[str, Any]]
    rule: dict[str, Any] | None
    doubts: list[str]
    counter_cases: list[str]
    line_changes: list[service.LineChange]
    questions: list[str]
    expert_note: str | None
    revision: int
    # The code of the rule after the store.
    node_code: str | None
    created_at: datetime
    # Only a draft in the state `temp` expires.
    expires_at: datetime
    # The expert must read the verses and judge them first (R5).
    judgement_needed: bool = False
    # No released verse supports the draft.
    no_source: bool = False
    # For an expert: the own judgement. For the owner: the newest one, after the review.
    judgement: str | None = None
    # The LLM step that runs now. The page reads the draft again until it is null.
    llm_step: LlmStepOut | None = None
    # The error code of the last LLM step.
    llm_error: str | None = None

    @field_validator("llm_step", mode="before")
    @classmethod
    def _step_comes_from_the_service(cls, value: object) -> object:
        """The column can have a step of a stopped process. `_show` gives the true state."""
        return None if isinstance(value, str) else value


class SourceOut(BaseModel):
    item_id: uuid.UUID
    ref: str
    text: str
    translation: str | None


class FoundOut(SourceOut):
    edition_code: str
    edition_title: str


class DraftDetail(DraftOut):
    # A passage that is no longer released is not here.
    passages: list[SourceOut] = []
    # The lines that stop the use of the rule. The engine never uses a rule with a flag.
    safety_flags: list[SafetyFlag] = []


def _show[T: DraftOut](
    session: Session, drafts: list[ForgeDraft], viewer: User, model: type[T]
) -> list[T]:
    """Give the drafts. Hide the text of each one that waits for a judgement of the viewer."""
    found = service.judging(session, drafts, viewer)
    result = []
    for draft in drafts:
        shown = model.model_validate(draft)
        shown.no_source = draft.id in found.no_source
        shown.judgement = found.texts.get(draft.id)
        state = service.llm_state(draft)
        if isinstance(state, tuple):
            shown.llm_step = LlmStepOut(step=state[0], since=state[1])
        else:
            shown.llm_error = state
        if draft.id in found.waiting:
            shown.judgement_needed = True
            shown.label = shown.connection = shown.rule = shown.expert_note = None
            shown.claims, shown.line_changes = [], []
            shown.doubts, shown.counter_cases, shown.questions = [], [], []
        result.append(shown)
    return result


def _detail(session: Session, draft: ForgeDraft, viewer: User) -> DraftDetail:
    [shown] = _show(session, [draft], viewer, DraftDetail)
    shown.passages = [
        SourceOut(**source) for source in service.sources(session, draft.passage_item_ids)
    ]
    if not shown.judgement_needed:
        shown.safety_flags = safety_flags(
            session, "rule", draft.label, draft.rule or {}, library="personal"
        )
    return shown


@router.get("/passages", response_model=list[FoundOut])
def passages_route(
    ref: Annotated[NoNul, Query(max_length=200)],
    actor: User = any_user,
    session: Session = DB_SESSION,
) -> list[dict[str, Any]]:
    """Find a released verse for a new draft. A reader has no other list of verses."""
    return service.find_passages(session, ref)


@router.post("/drafts", status_code=201, response_model=DraftDetail)
def start_route(
    body: StartBody, actor: User = any_user, session: Session = DB_SESSION
) -> DraftDetail:
    draft = service.start_draft(session, actor, body.passage_item_ids, body.area, body.label)
    return _detail(session, draft, actor)


@router.get("/drafts", response_model=list[DraftOut])
def list_route(actor: User = any_user, session: Session = DB_SESSION) -> list[DraftOut]:
    return _show(session, service.list_drafts(session, actor), actor, DraftOut)


@router.get("/reviews", response_model=list[DraftOut])
def reviews_route(actor: User = expert_only, session: Session = DB_SESSION) -> list[DraftOut]:
    """List the drafts that wait for the expert."""
    return _show(session, service.list_reviews(session, actor), actor, DraftOut)


@router.get("/drafts/{draft_id}", response_model=DraftDetail)
def get_route(
    draft_id: uuid.UUID, actor: User = any_user, session: Session = DB_SESSION
) -> DraftDetail:
    return _detail(session, service.get_draft(session, draft_id, actor), actor)


@router.put("/drafts/{draft_id}", response_model=DraftDetail)
def edit_route(
    draft_id: uuid.UUID, body: EditBody, actor: User = any_user, session: Session = DB_SESSION
) -> DraftDetail:
    draft = service.get_draft(session, draft_id, actor, lock=True)
    fields = body.model_dump(exclude_none=True)
    return _detail(session, service.edit_draft(session, draft, actor, **fields), actor)


@router.post("/drafts/{draft_id}/claims", response_model=DraftDetail, dependencies=_SLOT)
def claims_route(
    draft_id: uuid.UUID,
    actor: User = any_user,
    session: Session = DB_SESSION,
    llm: LlmClient = Depends(get_llm),
) -> DraftDetail | JSONResponse:
    """Let the LLM write the claims. They replace the present claims.

    The step can need more time than the limit of the web server (120 s). It then continues and
    saves its result. `llm_step` of the draft tells when it ends.
    """
    refused = limited(actor)
    if refused is not None:
        return refused
    draft = service.get_draft(session, draft_id, actor)
    return _detail(session, service.draft_claims(session, draft, actor, llm), actor)


@router.post("/drafts/{draft_id}/rule", response_model=DraftDetail, dependencies=_SLOT)
def rule_route(
    draft_id: uuid.UUID,
    rule_type: Literal["PROCEDURE"] | None = None,
    actor: User = any_user,
    session: Session = DB_SESSION,
    llm: LlmClient = Depends(get_llm),
) -> DraftDetail | JSONResponse:
    """Let the LLM write the lines of the rule. They replace the present lines. See claims_route.

    With `rule_type=PROCEDURE`, the draft becomes a procedure. The LLM writes its steps only if the
    draft has no step.
    """
    refused = limited(actor)
    if refused is not None:
        return refused
    draft = service.get_draft(session, draft_id, actor)
    return _detail(
        session,
        service.draft_rule(session, draft, actor, llm, procedure=rule_type is not None),
        actor,
    )


@router.get("/drafts/{draft_id}/conflicts", response_model=list[service.Conflict])
def conflicts_route(
    draft_id: uuid.UUID,
    actor: User = any_user,
    session: Session = DB_SESSION,
    embedder: Embedder = Depends(get_embedder),
) -> list[service.Conflict]:
    draft = service.get_draft(session, draft_id, actor)
    # The rules that are against the draft tell what the draft says.
    service.check_judged(session, draft, actor)
    return service.find_conflicts(session, draft, actor, embedder)


@router.post("/drafts/{draft_id}/ask-expert", response_model=DraftDetail)
def ask_expert_route(
    draft_id: uuid.UUID,
    body: QuestionsBody,
    actor: User = any_user,
    session: Session = DB_SESSION,
) -> DraftDetail:
    draft = service.get_draft(session, draft_id, actor, lock=True)
    return _detail(session, service.ask_expert(session, draft, actor, body.questions), actor)


@router.post("/drafts/{draft_id}/judgement", response_model=DraftDetail)
def judgement_route(
    draft_id: uuid.UUID,
    body: JudgementBody,
    actor: User = expert_only,
    session: Session = DB_SESSION,
) -> DraftDetail:
    """Record what the verses say. Then the answer has the text of the draft."""
    draft = service.get_draft(session, draft_id, actor, lock=True)
    service.judge(session, draft, actor, body.judgement)
    return _detail(session, draft, actor)


@router.post("/drafts/{draft_id}/expert-decision", response_model=DraftDetail | None)
def expert_route(
    draft_id: uuid.UUID,
    body: ExpertBody,
    actor: User = expert_only,
    session: Session = DB_SESSION,
) -> DraftDetail | None:
    """Give nothing after the decision, because the expert does not see the draft after it.

    If the content changed, there is no decision. Then the answer is the draft with the changes.
    """
    draft = service.get_draft(session, draft_id, actor, lock=True)
    service.check_judged(session, draft, actor)
    service.expert_decision(session, draft, actor, body.approve, body.note, body.revision)
    return _detail(session, draft, actor) if draft.state == "expert_review" else None


@router.post("/drafts/{draft_id}/decision", response_model=DraftDetail | None)
def decision_route(
    draft_id: uuid.UUID,
    body: DecisionBody,
    actor: User = any_user,
    session: Session = DB_SESSION,
) -> DraftDetail | None:
    """Store, edit, reject, or keep the draft. After `reject`, there is no draft.

    The answer to `store` or `keep` can have the state `temp`: the content changed after the
    approval, and nothing is stored. `line_changes` tells the changes.
    """
    draft = service.get_draft(session, draft_id, actor, lock=True)
    draft = service.decide(session, draft, actor, body.choice, body.library or "personal")
    return None if body.choice == "reject" else _detail(session, draft, actor)
