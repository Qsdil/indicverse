"""The references that an import must refuse. The importer uses this module."""

import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.bin.models import BlockedReference


def key_hash(key: str) -> str:
    """Hash the search key of a text. A different spelling with the same key is the same text."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def check_reference(
    session: Session, source_id: uuid.UUID, item_type: str, ref: str, key: str
) -> None:
    """Refuse a deleted reference of this source.

    A passage is refused with each text, until a person permits a corrected text. The deleted text
    stays refused. A reference can have many translations, so for them only the text counts.
    """
    query = select(BlockedReference).where(
        BlockedReference.source_id == source_id,
        BlockedReference.item_type == item_type,
        BlockedReference.ref == ref,
    )
    for block in session.execute(query).scalars():
        is_open = item_type == "passage" and block.allowed_at is None
        if is_open or key_hash(key) in block.text_hashes:
            message = "This reference was deleted. The import cannot add it again."
            raise AppError(409, "reference_blocked", message, {"ref": ref})
