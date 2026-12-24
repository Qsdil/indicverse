import uuid
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from sqlalchemy import ARRAY, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

RunStatus = Literal["running", "paused", "done"]
SectionStatus = Literal["queued", "waiting", "done", "failed"]
AnswerLabel = Literal["PAGE", "APPROVED", "RECALLED", "UNKNOWN"]
QuestionStatus = Literal["open", "approved", "corrected", "rejected"]
ProposalKind = Literal["claim", "rule", "procedure"]
# `link`: a relation to an item of a different book. `same_item`: the item says the same as this
# section, so the section is possibly new evidence for it.
StudyLinkKind = Literal["link", "same_item"]
StudyLinkType = Literal[
    "supports", "contradicts", "exception_to", "comments_on", "variant_of", "bridges_to"
]
STUDY_LINK_TYPES = get_args(StudyLinkType)
# `open` waits for an expert, and it has no link. `proposed` has a draft link with its own review.
StudyLinkStatus = Literal["open", "proposed", "accepted", "rejected", "replaced"]


def _now() -> datetime:
    return datetime.now(UTC)


class StudyRun(Base):
    """One study of an edition or of one chapter. An edition has only one active run."""

    __tablename__ = "study_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    edition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("editions.id"))
    chapter: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="running")
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    # This person is the author of the proposals, so they cannot approve them.
    started_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class StudySection(Base):
    """One pass of the study of 1 to 5 verses. A repeat adds a row, and the old row stays."""

    __tablename__ = "study_sections"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("study_runs.id", ondelete="CASCADE"))
    # The place in the run, from 1.
    position: Mapped[int] = mapped_column(Integer)
    pass_number: Mapped[int] = mapped_column(Integer, default=1)
    passage_item_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    # What each verse says. Each entry has the form of a line.
    understanding: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # The comment of a person, for this pass.
    comment: Mapped[str | None] = mapped_column(Text)
    # The persons whose comment or corrected answer went to the LLM in this pass, or in an
    # earlier pass of the section (Rulings K111 and K116).
    contributor_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), default=list
    )
    error: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class StudyQuestion(Base):
    __tablename__ = "study_questions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    section_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("study_sections.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    # The name of the field of the LLM, for example `why` or `daily_problem`.
    kind: Mapped[str] = mapped_column(String(20))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(20))
    # The passages of a PAGE answer, or the items of an APPROVED answer.
    source_item_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    status: Mapped[str] = mapped_column(String(20), default="open")
    # The answer of the person. The next pass gets it.
    correction: Mapped[str | None] = mapped_column(Text)
    # Each person who corrected the answer, also before a later decision (Ruling K116).
    writer_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class StudyProposal(Base):
    """A draft node that a section made. The node has the content, the review, and the release."""

    __tablename__ = "study_proposals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    section_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("study_sections.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(20))
    node_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    # The version that the study made. A person can add newer versions.
    node_version: Mapped[int] = mapped_column(Integer)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    doubts: Mapped[list[str]] = mapped_column(JSONB, default=list)


class StudyLink(Base):
    """A relation that the LLM proposes. Only a row with a type has a draft link."""

    __tablename__ = "study_links"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    section_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("study_sections.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(20))
    # The proposal of this section. A `same_item` has none, because the item is already there.
    from_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    from_passage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    to_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    to_passage_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # None: the LLM is not sure. An expert gives the type.
    type: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    # The exact words of the two books that prove the link.
    words_from: Mapped[str] = mapped_column(Text, default="")
    words_to: Mapped[str] = mapped_column(Text, default="")
    school_from: Mapped[str] = mapped_column(Text)
    school_to: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    # The number of the models that gave this relation.
    models_agree: Mapped[int] = mapped_column(Integer, default=1)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="open")
    link_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
