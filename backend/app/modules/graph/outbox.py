"""The changes that the Neo4j copy does not have yet.

The database triggers of migration 0050 add the rows. A row names an item and has no content of
it. So the sender reads the current state, and a purge leaves nothing in this table.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import BigInteger, DateTime, Identity, Integer, String, delete, func, select, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db import Base

KEEP = timedelta(days=7)


class Outbox(Base):
    """One change of one version of a node or a link."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer)
    op: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def pending(session: Session, limit: int) -> Sequence[Outbox]:
    """Give the oldest rows that wait."""
    query = select(Outbox).where(Outbox.done_at.is_(None)).order_by(Outbox.id).limit(limit)
    return session.execute(query).scalars().all()


def mark_done(session: Session, rows: Sequence[Outbox]) -> None:
    for row in rows:
        row.done_at = datetime.now(UTC)
    session.flush()


def mark_all_done(session: Session) -> None:
    query = update(Outbox).where(Outbox.done_at.is_(None))
    session.execute(query.values(done_at=datetime.now(UTC)))


def delete_old(session: Session) -> None:
    """Delete the old rows that the copy has."""
    session.execute(delete(Outbox).where(Outbox.done_at < datetime.now(UTC) - KEEP))


def delete_all_old(session: Session) -> None:
    """Delete also the old rows that wait. Then only `rebuild` gives a correct copy."""
    session.execute(delete(Outbox).where(Outbox.created_at < datetime.now(UTC) - KEEP))
