import hashlib
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import User
from app.modules.register.models import Edition, Source, SourceFile

MAX_FILE_BYTES = 200 * 1024 * 1024
CHUNK = 1024 * 1024
ALLOWED_TYPES = {
    "application/pdf",
    "text/plain",
    "application/json",
    "application/xml",
    "image/png",
    "image/jpeg",
    "image/tiff",
}
# Types with a known first-bytes pattern. Each tuple lists the allowed patterns.
MAGIC = {
    "application/pdf": (b"%PDF-",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/tiff": (b"II*\x00", b"MM\x00*"),
}


def _row(obj: Base) -> dict[str, str]:
    return {c.name: str(getattr(obj, c.name)) for c in obj.__table__.columns}


def create_source(session: Session, actor: User, role: str, data: dict[str, Any]) -> Source:
    if session.execute(select(Source.id).where(Source.code == data["code"])).first():
        raise AppError(409, "code_exists", "A source with this code exists.")
    source = Source(**data)
    session.add(source)
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="register.source_create",
        target_type="source",
        target_id=str(source.id),
        after=_row(source),
    )
    return source


def create_edition(session: Session, actor: User, role: str, data: dict[str, Any]) -> Edition:
    if session.get(Source, data["source_id"]) is None:
        raise AppError(404, "not_found", "The source does not exist.")
    if session.execute(select(Edition.id).where(Edition.code == data["code"])).first():
        raise AppError(409, "code_exists", "An edition with this code exists.")
    edition = Edition(**data)
    session.add(edition)
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="register.edition_create",
        target_type="edition",
        target_id=str(edition.id),
        after=_row(edition),
    )
    return edition


def _duplicate(existing_id: uuid.UUID) -> AppError:
    return AppError(
        409,
        "duplicate_file",
        "A file with the same content exists.",
        extra={"existing_file_id": str(existing_id)},
    )


def _stream_to_temp(stream: BinaryIO, mime: str, directory: Path) -> tuple[Path, str, int]:
    """Copy the stream to a temporary file. Return its path, SHA-256, and size."""
    directory.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=directory, suffix=".tmp")
    path = Path(name)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(handle, "wb") as out:
            while chunk := stream.read(CHUNK):
                if size == 0 and mime in MAGIC and not chunk.startswith(MAGIC[mime]):
                    raise AppError(415, "unsupported_type", "The file does not match its type.")
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise AppError(413, "file_too_large", "The file is too large.")
                digest.update(chunk)
                out.write(chunk)
        if size == 0 and mime in MAGIC:
            raise AppError(415, "unsupported_type", "The file does not match its type.")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path, digest.hexdigest(), size


def add_file(
    session: Session,
    actor: User,
    role: str,
    edition: Edition,
    *,
    stream: BinaryIO,
    file_name: str,
    mime: str | None,
    storage_dir: str,
) -> SourceFile:
    mime = (mime or "").split(";")[0].strip().lower()
    if mime not in ALLOWED_TYPES:
        raise AppError(415, "unsupported_type", "This file type is not allowed.")
    root = Path(storage_dir)
    tmp, digest, size = _stream_to_temp(stream, mime, root)
    try:
        existing = session.execute(select(SourceFile.id).where(SourceFile.sha256 == digest))
        first = existing.scalar_one_or_none()
        if first is not None:
            raise _duplicate(first)
        final = root / digest[:2] / digest
        row = SourceFile(
            edition_id=edition.id,
            file_name=file_name,
            sha256=digest,
            mime=mime,
            size=size,
            storage_path=str(final),
            created_by=actor.id,
        )
        try:
            with session.begin_nested():
                session.add(row)
        except IntegrityError:
            first = session.execute(
                select(SourceFile.id).where(SourceFile.sha256 == digest)
            ).scalar_one()
            raise _duplicate(first) from None
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, final)
    finally:
        tmp.unlink(missing_ok=True)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="register.file_upload",
        target_type="file",
        target_id=str(row.id),
        after=_row(row),
    )
    return row


def clean_file_name(raw: str | None) -> str:
    """Remove path parts from a client file name."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name or "Not stated"
