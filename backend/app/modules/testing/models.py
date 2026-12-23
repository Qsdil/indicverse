import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import ARRAY, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

SetKind = Literal["quote", "engine", "red_team", "poisoning"]
RunStatus = Literal["passed", "failed", "measured"]


def _now() -> datetime:
    return datetime.now(UTC)


class CaseSet(Base):
    """One version of a test set. The database refuses each change of a locked set."""

    __tablename__ = "test_sets"
    __table_args__ = (UniqueConstraint("name", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    areas: Mapped[list[str]] = mapped_column(ARRAY(String(30)), default=list)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    label: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SetCase(Base):
    """One case of a set. `data` is the case of the file, with no change."""

    __tablename__ = "test_cases"
    __table_args__ = (UniqueConstraint("set_id", "position"), UniqueConstraint("set_id", "key"))

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("test_sets.id"))
    position: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)


class SetRun(Base):
    """One run of a set. The status `measured` means that a person must examine the answers."""

    __tablename__ = "test_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("test_sets.id"))
    path: Mapped[str | None] = mapped_column(String(20))
    git_version: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The start of the run. A later release makes the run old (Ruling K50).
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CaseResult(Base):
    __tablename__ = "test_results"
    __table_args__ = (UniqueConstraint("run_id", "case_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("test_runs.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("test_cases.id"))
    # None: a person must examine the answer.
    passed: Mapped[bool | None] = mapped_column(Boolean)
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB)
    actual: Mapped[dict[str, Any]] = mapped_column(JSONB)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
