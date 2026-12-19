import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from indic_transliteration import sanscript
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import Area, User
from app.modules.register.models import Edition
from app.modules.review.service import open_item
from app.modules.search.normalize import text_key, to_key
from app.modules.texts.models import Passage, Translation

Pada = Annotated[str, Field(min_length=1, max_length=500)]
Padas = Annotated[list[Pada], Field(min_length=1, max_length=8)]


class ImportPassage(BaseModel):
    ref: str = Field(min_length=1)
    chapter: int | None = None
    verse: int | None = None
    padas: Padas


class ImportTranslation(BaseModel):
    ref: str = Field(min_length=1)
    language: str = Field(min_length=1, max_length=10)
    translator: str = Field(min_length=1)
    text: str = Field(min_length=1)


class ImportBody(BaseModel):
    # Unknown top-level keys, for example "_note", are ignored.
    edition_code: str
    area: Area
    passages: list[ImportPassage] = []
    translations: list[ImportTranslation] = []


@dataclass
class ImportResult:
    passages: int
    translations: int


def make_text(padas: list[str]) -> tuple[str, str]:
    """Return the Devanagari text and its IAST form."""
    text_dev = " ".join(padas)
    return text_dev, sanscript.transliterate(text_dev, sanscript.DEVANAGARI, sanscript.IAST)


def import_texts(
    session: Session, data: dict[str, Any], actor: User, role: str = "developer"
) -> ImportResult:
    try:
        body = ImportBody.model_validate(data)
    except ValidationError as error:
        raise AppError(422, "invalid_import", "The import data is not valid.") from error
    edition = session.execute(
        select(Edition).where(Edition.code == body.edition_code)
    ).scalar_one_or_none()
    if edition is None:
        raise AppError(404, "edition_not_found", "The edition does not exist.")
    area = body.area

    refs: dict[str, uuid.UUID] = {}
    passages = []
    for item in body.passages:
        ref = item.ref
        if ref in refs or _existing_ref(session, edition.id, ref):
            raise AppError(409, "ref_exists", "A passage with this ref exists.", {"ref": ref})
        text_dev, iast = make_text(item.padas)
        row = Passage(
            item_id=uuid.uuid4(),
            edition_id=edition.id,
            ref=ref,
            chapter=item.chapter,
            verse=item.verse,
            padas=item.padas,
            text_dev=text_dev,
            iast=iast,
            key_slp1=to_key(text_dev),
            status="draft",
            version=1,
            created_by=actor.id,
        )
        refs[ref] = row.item_id
        passages.append(row)

    translations = []
    for entry in body.translations:
        passage_item_id = refs.get(entry.ref) or _existing_ref(session, edition.id, entry.ref)
        if passage_item_id is None:
            raise AppError(
                422, "unknown_ref", "A translation has an unknown ref.", {"ref": entry.ref}
            )
        translations.append(
            Translation(
                item_id=uuid.uuid4(),
                passage_item_id=passage_item_id,
                language=entry.language,
                translator=entry.translator,
                text=entry.text,
                key_norm=text_key(entry.text),
                status="draft",
                version=1,
                created_by=actor.id,
            )
        )

    session.add_all(passages + translations)
    session.flush()
    new_rows: tuple[tuple[str, Sequence[Passage | Translation]], ...] = (
        ("passage", passages),
        ("translation", translations),
    )
    for item_type, rows in new_rows:
        for text_row in rows:
            open_item(
                session,
                item_type=item_type,
                item_id=text_row.item_id,
                version=text_row.version,
                area=area,
                author_id=actor.id,
            )
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="texts.import",
        target_type="edition",
        target_id=str(edition.id),
        after={
            "edition_code": edition.code,
            "passages": len(passages),
            "translations": len(translations),
            "passage_ids": [str(p.item_id) for p in passages],
            "translation_ids": [str(t.item_id) for t in translations],
        },
    )
    return ImportResult(passages=len(passages), translations=len(translations))


def _existing_ref(session: Session, edition_id: uuid.UUID, ref: str) -> uuid.UUID | None:
    """Return the item id of a passage with this ref that is not replaced."""
    return session.execute(
        select(Passage.item_id)
        .where(Passage.edition_id == edition_id, Passage.ref == ref, Passage.status != "replaced")
        .limit(1)
    ).scalar_one_or_none()
