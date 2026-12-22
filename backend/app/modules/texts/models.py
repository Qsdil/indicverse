import uuid
from datetime import UTC, datetime
from typing import Literal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    Select,
    String,
    Text,
    UniqueConstraint,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

TextStatus = Literal["draft", "approved", "rejected", "released", "replaced"]


def _now() -> datetime:
    return datetime.now(UTC)


class Passage(Base):
    __tablename__ = "passages"
    __table_args__ = (UniqueConstraint("item_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    edition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("editions.id"))
    ref: Mapped[str] = mapped_column(Text)
    chapter: Mapped[int | None] = mapped_column(Integer)
    verse: Mapped[int | None] = mapped_column(Integer)
    padas: Mapped[list[str]] = mapped_column(JSONB)
    text_dev: Mapped[str] = mapped_column(Text)
    iast: Mapped[str] = mapped_column(Text)
    key_slp1: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1)
    # Why the editor made this version. It is null when there is no known reason.
    change_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    release_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # The vector has 4 kB, and almost no code reads it. So a query of the row does not load it.
    embedding = mapped_column(Vector(1024), nullable=True, deferred=True)


class Translation(Base):
    __tablename__ = "translations"
    __table_args__ = (UniqueConstraint("item_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    passage_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    language: Mapped[str] = mapped_column(String(10))
    translator: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    key_norm: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    release_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    embedding = mapped_column(Vector(1024), nullable=True, deferred=True)


TEXT_MODELS: dict[str, type[Passage] | type[Translation]] = {
    "passage": Passage,
    "translation": Translation,
}


def select_text(model: type[Passage] | type[Translation]) -> Select[Passage | Translation]:
    """Select the rows of a model from TEXT_MODELS. The type checker then knows both models."""
    return select(model)
