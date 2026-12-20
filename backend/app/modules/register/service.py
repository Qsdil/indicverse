import fcntl
import hashlib
import os
import tempfile
import time
import unicodedata
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base, if_request_fails
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import User
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.search.reference import alias_key

MAX_FILE_BYTES = 200 * 1024 * 1024
CHUNK = 1024 * 1024
# A temporary file of this age is from a program that stopped.
TEMP_SECONDS = 24 * 60 * 60
# Fixed key for the transaction-level advisory lock of the source aliases.
ALIAS_LOCK_KEY = 7_406_201_002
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


def _check_aliases(session: Session, data: dict[str, Any]) -> None:
    """Refuse an alias of a different source. A reference must name only one source."""
    used = {
        alias_key(alias): code
        for code, aliases in session.execute(select(Source.code, Source.aliases))
        for alias in (code, *aliases)
    }
    for alias in (data["code"], *data["aliases"]):
        key = alias_key(alias)
        if key and key in used:
            raise AppError(
                409,
                "alias_exists",
                f'The source {used[key]} has the alias "{alias}".',
                extra={"alias": alias, "source_code": used[key]},
            )


def create_source(session: Session, actor: User, role: str, data: dict[str, Any]) -> Source:
    # Without the lock, two parallel requests could add the same alias.
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": ALIAS_LOCK_KEY})
    if session.execute(select(Source.id).where(Source.code == data["code"])).first():
        raise AppError(409, "code_exists", "A source with this code exists.")
    _check_aliases(session, data)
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


def file_path(row: SourceFile, storage_dir: str) -> Path:
    """Give the place of a stored file. The path of a row from before 0017 can be absolute."""
    return Path(storage_dir) / row.storage_path


@contextmanager
def _locked(directory: Path) -> Iterator[None]:
    """Let only one process change the files of a directory."""
    handle = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)


def _inode(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except FileNotFoundError:
        return None
    return found.st_dev, found.st_ino


def _remove_stored(path: Path, inode: tuple[int, int] | None) -> None:
    """Remove a stored file. If a different request replaced it, that request owns the file."""
    with _locked(path.parent):
        if inode is not None and _inode(path) == inode:
            path.unlink()


def _delete_old_temp(directory: Path) -> None:
    """Delete the temporary files that a stopped program left."""
    limit = time.time() - TEMP_SECONDS
    for path in directory.glob("*.tmp"):
        try:
            if path.stat().st_mtime < limit:
                path.unlink()
        except FileNotFoundError:
            continue  # A parallel upload deleted it.


def _stream_to_temp(stream: BinaryIO, mime: str, directory: Path) -> tuple[Path, str, int]:
    """Copy the stream to a temporary file. Return its path, SHA-256, and size."""
    directory.mkdir(parents=True, exist_ok=True)
    _delete_old_temp(directory)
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
        if size == 0:
            raise AppError(422, "empty_file", "The file is empty.")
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
        row = SourceFile(
            edition_id=edition.id,
            file_name=file_name,
            sha256=digest,
            mime=mime,
            size=size,
            storage_path=f"{digest[:2]}/{digest}",
            created_by=actor.id,
        )
        try:
            with session.begin_nested():
                session.add(row)
        except IntegrityError:
            first = session.execute(
                select(SourceFile.id).where(SourceFile.sha256 == digest)
            ).scalar_one_or_none()
            if first is None:
                raise
            raise _duplicate(first) from None
        final = file_path(row, storage_dir)
        final.parent.mkdir(parents=True, exist_ok=True)
        with _locked(final.parent):
            if_request_fails(session, partial(_remove_stored, final, _inode(tmp)))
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
    """Remove path parts and control characters from a client file name."""
    visible = "".join(char for char in raw or "" if unicodedata.category(char) != "Cc")
    name = visible.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name or "Not stated"
