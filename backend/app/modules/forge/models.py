import uuid
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from sqlalchemy import ARRAY, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

Connection = Literal["citation", "commentary", "same_concept", "analogy"]
CONNECTIONS = get_args(Connection)
LlmStep = Literal["claims", "rule"]
State = Literal["temp", "expert_review", "expert_approved", "user_approved", "stored"]


def _now() -> datetime:
    return datetime.now(UTC)


class ForgeDraft(Base):
    """A draft of a rule. It is private, and it is never a node before the store (Ruling K36)."""

    __tablename__ = "forge_drafts"
    __table_args__ = {"schema": "personal"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(String(20), default="temp")
    label: Mapped[str] = mapped_column(Text)
    area: Mapped[str] = mapped_column(String(30))
    passage_item_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    # Why the passages belong together. None: nobody told it.
    connection: Mapped[str | None] = mapped_column(String(20))
    # What each verse says, with one line for each claim.
    claims: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # The form of RuleData. None: the rule is not written.
    rule: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    doubts: Mapped[list[str]] = mapped_column(JSONB, default=list)
    counter_cases: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # The version of each passage, by its item id, that the expert gets to read.
    passage_versions: Mapped[dict[str, int]] = mapped_column(JSONB, default=dict)
    # The lines that lost their support in check_lines, and the passages with a new version.
    line_changes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # The questions for the expert, and the answer.
    questions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    expert_note: Mapped[str | None] = mapped_column(Text)
    # The expert who approved the draft.
    expert_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Each edit adds 1. An expert decides on the revision that they read.
    revision: Mapped[int] = mapped_column(Integer, default=1)
    # The LLM step that runs now, and its start. A stopped process can leave them (see llm_state).
    llm_step: Mapped[str | None] = mapped_column(String(20))
    llm_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The error code of the last step. The next step or a change of the draft removes it.
    llm_error: Mapped[str | None] = mapped_column(String(50))
    # The code of the rule after the store.
    node_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ForgeJudgement(Base):
    """What an expert says about the verses, before the expert sees the draft (R5)."""

    __tablename__ = "forge_judgements"
    __table_args__ = {"schema": "personal"}

    draft_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personal.forge_drafts.id", ondelete="CASCADE"), primary_key=True
    )
    expert_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    text: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
