import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _now() -> datetime:
    return datetime.now(UTC)


class AreaSetting(Base):
    """An area that is not public gives no shared rule to an answer."""

    __tablename__ = "area_settings"

    area: Mapped[str] = mapped_column(String(30), primary_key=True)
    public: Mapped[bool] = mapped_column(Boolean, default=False)
    test_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Situation(Base):
    """The description of a situation and its facts. It is personal data of one user."""

    __tablename__ = "situations"
    __table_args__ = {"schema": "personal"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    query: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(10))
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AnswerPath(Base):
    """The switch of one way to make an answer. A path with no row is off."""

    __tablename__ = "answer_paths"

    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class StoredAnswer(Base):
    """An answer of one user. The body keeps ids and results. It has no verse and no rule text."""

    __tablename__ = "answers"
    __table_args__ = {"schema": "personal"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    situation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("personal.situations.id", ondelete="CASCADE")
    )
    path: Mapped[str] = mapped_column(ForeignKey("answer_paths.name"))
    language: Mapped[str] = mapped_column(String(10))
    verdict: Mapped[str] = mapped_column(String(20))
    rule_versions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
