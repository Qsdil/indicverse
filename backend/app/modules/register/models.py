import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    ARRAY,
    CHAR,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

NOT_STATED = "Not stated"


def _now() -> datetime:
    return datetime.now(UTC)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    title_en: Mapped[str] = mapped_column(Text)
    title_iast: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    title_dev: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    title_hi: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    author: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    tradition_tags: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    period: Mapped[str] = mapped_column(String(20))
    language: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    script: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    area: Mapped[str] = mapped_column(String(30))


class Edition(Base):
    __tablename__ = "editions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"))
    code: Mapped[str] = mapped_column(String(50), unique=True)
    title: Mapped[str] = mapped_column(Text)
    editor: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    publisher: Mapped[str] = mapped_column(Text, default=NOT_STATED)
    year: Mapped[int | None] = mapped_column(Integer)
    rights_status: Mapped[str] = mapped_column(String(20), default="unknown")
    show_page_images: Mapped[bool] = mapped_column(Boolean, default=False)
    licence_note: Mapped[str] = mapped_column(Text, default=NOT_STATED)


class SourceFile(Base):
    __tablename__ = "files"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    edition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("editions.id"))
    file_name: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(CHAR(64), unique=True)
    mime: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(BigInteger)
    storage_path: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    intake_status: Mapped[str] = mapped_column(String(20), default="queued")
    intake_error: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str | None] = mapped_column(String(20))
    page_count: Mapped[int | None] = mapped_column(Integer)


def file_path(row: SourceFile, storage_dir: str) -> Path:
    """Give the place of a stored file. The path of a row from before 0017 can be absolute."""
    return Path(storage_dir) / row.storage_path
