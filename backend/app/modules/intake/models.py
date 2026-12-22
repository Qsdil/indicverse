import uuid

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("file_id", "number"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id"))
    number: Mapped[int] = mapped_column(Integer)
    # The paths are relative to the storage directory.
    image_path: Mapped[str] = mapped_column(Text)
    clean_image_path: Mapped[str | None] = mapped_column(Text)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    # Only a good text layer is here. A bad one must not become text.
    text_layer: Mapped[str | None] = mapped_column(Text)
    text_source: Mapped[str] = mapped_column(String(20))
