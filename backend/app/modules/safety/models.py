from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class SafetyRule(Base):
    """A locked safety rule. Only a migration can write this table."""

    __tablename__ = "safety_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int]
    topic: Mapped[str]
    language: Mapped[str]
    pattern: Mapped[str]
    kind: Mapped[str]
