import uuid
from datetime import UTC, datetime
from typing import Literal, get_args

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

ReviewStatus = Literal["open", "approved", "rejected", "replaced"]

# `questions`: the everyday questions of a rule. The item id is the item id of the rule.
ItemType = Literal["passage", "translation", "commentary", "page_text", "node", "link", "questions"]
ITEM_TYPES = get_args(ItemType)
# The judgement of the sources is also a row of the approvals. `note` has its text.
DECISIONS = ("approve", "reject", "add_detail", "ask_expert", "judgement")


def _now() -> datetime:
    return datetime.now(UTC)


class ReviewItem(Base):
    __tablename__ = "review_items"
    __table_args__ = (UniqueConstraint("item_type", "item_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_type: Mapped[str] = mapped_column(String(20))
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer)
    area: Mapped[str] = mapped_column(String(30))
    risk: Mapped[str] = mapped_column(String(10), default="normal")
    required_approvals: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="open")
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    # The codes of the parser issues of an imported verse, for example "check_text".
    issue_codes: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    review_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_items.id"))
    approver_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(30))
    decision: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
