import uuid
from dataclasses import dataclass, fields
from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db import Base


def _now() -> datetime:
    return datetime.now(UTC)


class AdaptParam(Base):
    __tablename__ = "adapt_params"

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[float] = mapped_column(Float)
    version: Mapped[int] = mapped_column(Integer, default=1)
    reason: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


@dataclass(frozen=True)
class QuoteParams:
    found_ratio: float
    close_ratio: float
    semantic_min: float
    min_found_key_len: int
    translation_found_ratio: float
    translation_min_len: int
    min_close_key_len: int


# The values from the Global Constraints, Ruling R26, and Ruling R38. They apply when a row
# is missing.
DEFAULTS = QuoteParams(
    found_ratio=100,
    close_ratio=75,
    semantic_min=0.80,
    min_found_key_len=12,
    translation_found_ratio=100,
    translation_min_len=30,
    min_close_key_len=8,
)


def get_params(session: Session) -> QuoteParams:
    """Read the quote thresholds from adapt_params. Use the default for a missing row."""
    rows = dict(
        session.execute(
            select(AdaptParam.name, AdaptParam.value).where(AdaptParam.name.like("quote.%"))
        ).all()
    )
    values = {}
    for field in fields(QuoteParams):
        value = rows.get(f"quote.{field.name}", getattr(DEFAULTS, field.name))
        values[field.name] = int(value) if field.type is int else value
    return QuoteParams(**values)
