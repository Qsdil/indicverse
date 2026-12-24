"""The routes of the book study. The proposals use the routes of the review queue."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.modules.auth.deps import require_roles
from app.modules.auth.models import Area, User
from app.modules.knowledge.types import Storable
from app.modules.review.service import CannotDecide
from app.modules.study import service
from app.modules.study.models import (
    AnswerLabel,
    ProposalKind,
    QuestionStatus,
    RunStatus,
    SectionStatus,
    StudyLinkKind,
    StudyLinkStatus,
    StudyLinkType,
    StudyProposal,
)
from app.modules.texts.importer import Text
from app.modules.texts.reading import MAX_INTEGER

router = APIRouter(prefix="/api/v1", tags=["study"])
starter = Depends(require_roles("developer", "superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))
Note = Annotated[Text, Field(max_length=2000), Storable]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartBody(_Body):
    edition_id: uuid.UUID
    # Without it, the study has all the chapters.
    chapter: Annotated[int, Field(ge=0, le=MAX_INTEGER)] | None = None


class RepeatBody(_Body):
    comment: Note | None = None


class QuestionBody(_Body):
    decision: service.QuestionDecision
    # Only `correct` has an answer.
    answer: Note | None = None


class ProposalBody(_Body):
    # The version that the person read.
    base_version: int
    # All the data of the new version, in the form of the item.
    data: dict[str, Any]
    reason: Note | None = None


class LinkBody(_Body):
    decision: service.LinkDecision
    # `accept` of a `link` needs it.
    type: StudyLinkType | None = None


class RunOut(BaseModel):
    id: uuid.UUID
    edition_id: uuid.UUID
    edition_code: str
    chapter: int | None
    status: RunStatus
    model: str
    prompt_version: str
    started_by: uuid.UUID
    created_at: datetime
    # The number of sections for each status.
    counts: dict[SectionStatus, int]


class SectionRow(BaseModel):
    id: uuid.UUID
    position: int
    pass_number: int
    passage_item_ids: list[uuid.UUID]
    refs: list[str]
    status: SectionStatus
    error: str | None


class RunDetail(RunOut):
    # The newest pass of each section.
    sections: list[SectionRow]


class PassOut(BaseModel):
    id: uuid.UUID
    pass_number: int


class PassageOut(BaseModel):
    item_id: uuid.UUID
    version: int
    ref: str
    text: str
    translation: str | None


class _Decision(BaseModel):
    """Tell if the present user can decide now. The judgement of the verses is separate."""

    can_decide: bool
    cannot_decide_reason: CannotDecide | None


class QuestionOut(_Decision):
    id: uuid.UUID
    kind: str
    question: str
    answer: str
    label: AnswerLabel
    source_item_ids: list[uuid.UUID]
    status: QuestionStatus
    correction: str | None
    decided_by: uuid.UUID | None


class ProposalOut(_Decision):
    id: uuid.UUID
    kind: ProposalKind
    item_id: uuid.UUID
    code: str
    # The newest version of the item. A person can have changed the proposal.
    version: int
    status: str
    # These fields are null before the judgement of the reader, and after a delete of a verse.
    label: str | None
    data: dict[str, Any] | None
    doubts: list[str]
    judgement_needed: bool
    review_item_id: uuid.UUID | None
    review_status: str | None


class ItemRef(BaseModel):
    item_id: uuid.UUID
    code: str
    label: str


class StudyLinkOut(_Decision):
    id: uuid.UUID
    kind: StudyLinkKind
    status: StudyLinkStatus
    model: str
    models_agree: int
    # The draft link and its review. They are null while the relation has no type.
    link_item_id: uuid.UUID | None
    link_status: str | None
    review_item_id: uuid.UUID | None
    review_status: str | None
    # The two verses always show. A `same_item` has no `to_passage`.
    from_passage: PassageOut | None
    to_passage: PassageOut | None
    # Before the judgement of the reader, each field after this one is null. After a delete of a
    # verse of the section, they are also null.
    judgement_needed: bool
    type: StudyLinkType | None
    reason: str | None
    from_item: ItemRef | None
    to_item: ItemRef | None
    words_from: str | None
    words_to: str | None
    school_from: str | None
    school_to: str | None


class SectionOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    position: int
    pass_number: int
    passes: list[PassOut]
    status: SectionStatus
    error: str | None
    area: Area
    model: str
    # The reader must judge the verses of a proposal first (R5). Then the text shows.
    judgement_needed: bool
    # A person deleted a verse of this section.
    reference_removed: bool
    passages: list[PassageOut]
    comment: str | None
    understanding: list[dict[str, Any]]
    questions: list[QuestionOut]
    proposals: list[ProposalOut]
    links: list[StudyLinkOut]


@router.post("/study-runs", status_code=201, response_model=RunOut)
def start_route(
    body: StartBody, actor: User = starter, session: Session = DB_SESSION
) -> dict[str, Any]:
    run = service.start_run(session, actor, body.edition_id, body.chapter)
    return service.show_run(session, run)


@router.get("/study-runs", response_model=list[RunOut])
def list_route(
    edition_id: Annotated[uuid.UUID | None, Query()] = None,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> list[dict[str, Any]]:
    return service.list_runs(session, edition_id)


@router.get("/study-runs/{run_id}", response_model=RunDetail)
def get_run_route(
    run_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> dict[str, Any]:
    return service.show_run_sections(session, run_id)


@router.post("/study-runs/{run_id}/pause", response_model=RunOut)
def pause_route(
    run_id: uuid.UUID, actor: User = starter, session: Session = DB_SESSION
) -> dict[str, Any]:
    return service.show_run(session, service.pause(session, run_id, actor))


@router.post("/study-runs/{run_id}/continue", response_model=RunOut)
def continue_route(
    run_id: uuid.UUID, actor: User = starter, session: Session = DB_SESSION
) -> dict[str, Any]:
    return service.show_run(session, service.resume(session, run_id, actor))


@router.get("/study-sections/{section_id}", response_model=SectionOut)
def section_route(
    section_id: uuid.UUID, actor: User = staff, session: Session = DB_SESSION
) -> dict[str, Any]:
    return service.show_section(session, section_id, actor)


@router.post("/study-sections/{section_id}/repeat", status_code=201, response_model=SectionOut)
def repeat_route(
    section_id: uuid.UUID,
    body: RepeatBody,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    """Give the new pass. It has no result before the worker studies it."""
    new = service.repeat_section(session, section_id, actor, body.comment)
    return service.show_section(session, new.id, actor)


@router.post("/study-questions/{question_id}/decision", response_model=SectionOut)
def question_route(
    question_id: uuid.UUID,
    body: QuestionBody,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    row = service.decide_question(session, question_id, actor, body.decision, body.answer)
    return service.show_section(session, row.section_id, actor)


@router.put("/study-proposals/{proposal_id}", response_model=SectionOut)
def proposal_route(
    proposal_id: uuid.UUID,
    body: ProposalBody,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    service.edit_proposal(session, proposal_id, body.base_version, body.data, actor, body.reason)
    section_id = session.get_one(StudyProposal, proposal_id).section_id
    return service.show_section(session, section_id, actor)


@router.post("/study-links/{study_link_id}/decision", response_model=SectionOut)
def link_route(
    study_link_id: uuid.UUID,
    body: LinkBody,
    actor: User = staff,
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    row = service.decide_link(session, study_link_id, actor, body.decision, body.type)
    return service.show_section(session, row.section_id, actor)
