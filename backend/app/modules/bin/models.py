import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _now() -> datetime:
    return datetime.now(UTC)


class BinItem(Base):
    """One delete of a text. The columns `impact` and `restore` have ids and statuses, no text."""

    __tablename__ = "bin"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_type: Mapped[str] = mapped_column(String(20))
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    ref: Mapped[str] = mapped_column(Text)
    area: Mapped[str] = mapped_column(String(30))
    reason: Mapped[str] = mapped_column(Text)
    impact: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The old status of each changed row: {type: {row id: status}}. The type "review" is also here.
    restore: Mapped[dict[str, dict[str, str]]] = mapped_column(JSONB)
    deleted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    restored_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restore_reason: Mapped[str | None] = mapped_column(Text)
    purged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BlockedReference(Base):
    """A deleted reference of a source. The import refuses it."""

    __tablename__ = "blocked_references"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    bin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bin.id"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"))
    item_type: Mapped[str] = mapped_column(String(20))
    ref: Mapped[str] = mapped_column(Text)
    text_hashes: Mapped[list[str]] = mapped_column(ARRAY(String(64)))
    allowed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
