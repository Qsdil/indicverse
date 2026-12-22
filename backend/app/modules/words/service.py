"""The import of a dictionary from a CSV file."""

import csv
import io
import uuid
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import breaks_constraint
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import User
from app.modules.register.models import NOT_STATED
from app.modules.search.letters import has_letter
from app.modules.search.normalize import to_key
from app.modules.words.models import Dictionary, DictionaryEntry

MAX_FILE_BYTES = 20_000_000
MAX_ROW_CHARS = 5_000
COLUMNS = ["headword", "grammar", "senses"]
BATCH = 1_000


def _bad(message: str, line: int | None = None) -> AppError:
    extra = None if line is None else {"line": line}
    return AppError(422, "invalid_dictionary", message, extra)


def _read_rows(data: bytes) -> list[tuple[int, list[str]]]:
    if len(data) > MAX_FILE_BYTES:
        raise _bad("The file is too large.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _bad("The file is not UTF-8.") from None
    if "\x00" in text:
        raise _bad("The file has a NUL character.")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows: list[tuple[int, list[str]]] = []
    while True:
        # A quoted field can have line breaks. A row starts on the line after the last row.
        start = reader.line_num + 1
        try:
            row = next(reader)
        except StopIteration:
            return rows
        except csv.Error as error:
            raise _bad(f"Line {start}: the CSV is not valid. {error}.", start) from None
        rows.append((start, row))


def _parse(data: bytes) -> list[dict[str, Any]]:
    rows = _read_rows(data)
    if not rows or [cell.strip() for cell in rows[0][1]] != COLUMNS:
        raise _bad("The first line must be: " + ",".join(COLUMNS) + ".", 1)
    entries = []
    for line, row in rows[1:]:
        if not row:
            continue
        if sum(map(len, row)) > MAX_ROW_CHARS:
            raise _bad(f"Line {line}: the row is too long.", line)
        if len(row) != len(COLUMNS):
            raise _bad(f"Line {line}: the row needs {len(COLUMNS)} columns.", line)
        headword, grammar, senses = (cell.strip() for cell in row)
        key = to_key(headword) if has_letter(headword) else ""
        if not key:
            raise _bad(f"Line {line}: the headword has no Sanskrit letters.", line)
        parts = [part.strip() for part in senses.split("|") if part.strip()]
        if not parts:
            raise _bad(f"Line {line}: the row has no sense.", line)
        entries.append(
            {
                "headword_dev": headword,
                "key_slp1": key,
                "grammar": grammar or NOT_STATED,
                "senses": parts,
                "line": line,
            }
        )
    if not entries:
        raise _bad("The file has no entries.")
    return entries


def _code_exists(session: Session, code: str) -> bool:
    query = select(Dictionary.id).where(func.lower(Dictionary.code) == code.lower())
    return session.execute(query).first() is not None


def import_dictionary(
    session: Session,
    data: bytes,
    *,
    code: str,
    title: str,
    licence_note: str,
    actor: User,
    role: str,
) -> int:
    """Add one dictionary and all its entries. Add nothing if one row is not valid."""
    if not licence_note.strip():
        raise _bad("The licence note is necessary.")
    code = code.strip()
    if not code or len(code) > 50 or not title.strip():
        raise _bad("The code (50 characters or less) and the title are necessary.")
    entries = _parse(data)
    exists = AppError(409, "dictionary_exists", f"A dictionary with the code {code} exists.")
    if _code_exists(session, code):
        raise exists
    dictionary = Dictionary(
        id=uuid.uuid4(),
        code=code,
        title=title.strip(),
        licence_note=licence_note.strip(),
        created_by=actor.id,
    )
    try:
        with session.begin_nested():
            session.add(dictionary)
            session.flush()
    except IntegrityError as error:
        if breaks_constraint(error, "dictionaries_code_key") or breaks_constraint(
            error, "dictionaries_code_lower_idx"
        ):
            raise exists from None
        raise
    for start in range(0, len(entries), BATCH):
        batch = [{**row, "dictionary_id": dictionary.id} for row in entries[start : start + BATCH]]
        session.execute(insert(DictionaryEntry), batch)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="words.import",
        target_type="dictionary",
        target_id=str(dictionary.id),
        after={"code": code, "entries": len(entries)},
    )
    return len(entries)
