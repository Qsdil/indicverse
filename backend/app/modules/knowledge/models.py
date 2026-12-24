import uuid
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

NodeType = Literal[
    "source",
    "passage",
    "word",
    "sense",
    "entity",
    "claim",
    "rule",
    "principle",
    "problem",
    "idea",
    "question",
    "shelf",
]
NODE_TYPES = get_args(NodeType)
LinkType = Literal[
    "from",
    "mentions",
    "has_sense",
    "refers_to",
    "supports",
    "contradicts",
    "exception_to",
    "comments_on",
    "variant_of",
    "bridges_to",
]
Library = Literal["shared", "personal"]
# What a person can tell. The system gives the triggers source_changed and reference_removed.
Trigger = Literal["new_text", "corrected_text", "expert_note", "feedback", "failed_test"]
UpdateKind = Literal[
    "supports",
    "adds_condition",
    "adds_exception",
    "narrows",
    "broadens",
    "contradicts",
    "replaces_source_text",
    "no_change",
]
UpdateDecision = Literal["accept", "edit", "reject", "keep_both", "ask_expert"]
# A released item that becomes stale keeps its release. So each of the two is the active version.
ACTIVE_STATUSES = ("released", "stale")


def _now() -> datetime:
    return datetime.now(UTC)


class Node(Base):
    """One version of a knowledge item. All the versions have the same item_id and code."""

    __tablename__ = "nodes"
    __table_args__ = (UniqueConstraint("item_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, default=1)
    type: Mapped[str] = mapped_column(String(20))
    code: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    area: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    library: Mapped[str] = mapped_column(String(10), default="shared")
    # Only a personal item has an owner.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    reason: Mapped[str | None] = mapped_column(Text)
    release_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # Only the version 1 of an item from `keep_both` has it. The authors of the source stay authors.
    source_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    @property
    def had_release(self) -> bool:
        return self.release_id is not None


class Link(Base):
    """One version of a link between two knowledge items."""

    __tablename__ = "links"
    __table_args__ = (UniqueConstraint("item_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, default=1)
    from_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    to_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    type: Mapped[str] = mapped_column(String(20))
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    evidence_passage_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    origin_source: Mapped[str] = mapped_column(Text, default="Not stated")
    origin_version: Mapped[str] = mapped_column(Text, default="Not stated")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    release_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class NodeEmbedding(Base):
    """The embedding of one released node version. The embed job writes it."""

    __tablename__ = "node_embeddings"

    node_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(1024))


class RuleUpdate(Base):
    """New information about one version of a rule, and the decision of a person about it."""

    __tablename__ = "rule_updates"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rule_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    # The active version of that time. After the release of a newer version, the update is closed.
    rule_version: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(30))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    # The new version of the rule. Its review and its release are the usual ones.
    draft_version: Mapped[int | None] = mapped_column(Integer)
    # None and ask_expert: the update waits for a decision.
    decision: Mapped[str | None] = mapped_column(String(20))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
