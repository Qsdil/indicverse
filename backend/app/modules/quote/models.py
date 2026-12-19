import uuid
from datetime import UTC, datetime

from sqlalchemy import ARRAY, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _now() -> datetime:
    return datetime.now(UTC)


class ConsentedAnswer(Base):
    """A query that the user agreed to share. The table has no IP address and no client key."""

    __tablename__ = "consented_answers"
    __table_args__ = {"schema": "personal"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    query: Mapped[str] = mapped_column(Text)
    ui_language: Mapped[str] = mapped_column(String(5))
    verdict: Mapped[str] = mapped_column(String(20))
    refs: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)


class RateCounter(Base):
    __tablename__ = "rate_counters"

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
