import uuid
from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _now() -> datetime:
    return datetime.now(UTC)


class RuleQuestion(Base):
    """One everyday question. It is an inference, and never a text of a source."""

    __tablename__ = "rule_questions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("question_sets.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    language: Mapped[str] = mapped_column(String(2))
    text: Mapped[str] = mapped_column(Text)
    # The text_key of the text, for the word match.
    key: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))


class QuestionSet(Base):
    """One version of the questions of a rule. A person decides on all of them together."""

    __tablename__ = "question_sets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # The item id of the rule. The review item of the questions has the same id.
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer)
    # The questions are stale if the active version of the rule is a different one.
    rule_version: Mapped[int] = mapped_column(Integer)
    # draft, approved, rejected, or replaced.
    status: Mapped[str] = mapped_column(String(20), default="draft")
    # None: a person wrote the questions.
    model: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    questions: Mapped[list[RuleQuestion]] = relationship(
        order_by=RuleQuestion.position, lazy="selectin"
    )
