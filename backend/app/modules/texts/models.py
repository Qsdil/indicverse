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
TextOrigin = Literal["etext", "ocr_a", "ocr_b", "edited"]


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


class Commentary(Base):
    __tablename__ = "commentaries"
    __table_args__ = (UniqueConstraint("item_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    passage_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    commentator: Mapped[str] = mapped_column(Text)
    school: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(Text)
    key_norm: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    release_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    embedding = mapped_column(Vector(1024), nullable=True, deferred=True)


class PassagePage(Base):
    """A page that has a part of a passage. The link is to the item, not to one version."""

    __tablename__ = "passage_pages"

    passage_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id"), primary_key=True)
    # The order of the pages of the passage, from 1.
    position: Mapped[int] = mapped_column(Integer)


class TextVersion(Base):
    """One version of the text of a page. All the versions of a page have the same item_id."""

    __tablename__ = "text_versions"
    __table_args__ = (
        UniqueConstraint("page_id", "version"),
        UniqueConstraint("item_id", "version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id"))
    text: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    version: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    reason: Mapped[str | None] = mapped_column(Text)


# The public text types. Only these types can have a release.
type PublicText = Passage | Translation | Commentary
TEXT_MODELS: dict[str, type[Passage] | type[Translation] | type[Commentary]] = {
    "passage": Passage,
    "translation": Translation,
    "commentary": Commentary,
}

# The types that need a review. A page text is never public, so it is not in TEXT_MODELS.
REVIEW_MODELS: dict[
    str, type[Passage] | type[Translation] | type[Commentary] | type[TextVersion]
] = {
    **TEXT_MODELS,
    "page_text": TextVersion,
}


def select_text[Row: (PublicText, Passage | Translation | Commentary | TextVersion)](
    model: type[Row],
) -> Select[Row]:
    """Select the rows of a model from one of the maps. The type checker then knows the models."""
    return select(model)
