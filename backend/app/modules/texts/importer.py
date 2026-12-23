import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Self

from indic_transliteration import sanscript
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import Area, User
from app.modules.bin.blocks import check_reference
from app.modules.register.models import Edition
from app.modules.review.service import open_item
from app.modules.search.letters import has_letter
from app.modules.search.normalize import text_key, to_key
from app.modules.texts.models import (
    GONE_STATUSES,
    Commentary,
    Passage,
    PublicText,
    Translation,
)


def _has_no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("The text has a NUL character.")
    return value


def _has_text(value: str) -> str:
    if not value.strip():
        raise ValueError("The text is empty.")
    return value


def _has_letter(value: str) -> str:
    if not has_letter(value):
        raise ValueError("The line has no letter.")
    return value


NoNul = Annotated[str, AfterValidator(_has_no_nul)]
Text = Annotated[NoNul, Field(min_length=1), AfterValidator(_has_text)]
Ref = Annotated[Text, Field(max_length=100)]
# The import limits of a passage.
MAX_PADAS = 8
MAX_PADA_LENGTH = 500

Pada = Annotated[Text, Field(max_length=MAX_PADA_LENGTH), AfterValidator(_has_letter)]
Padas = Annotated[list[Pada], Field(min_length=1, max_length=MAX_PADAS)]


def over_limit(padas: list[str]) -> bool:
    """Tell if a passage has too many padas, or a pada that is too long for an import."""
    return len(padas) > MAX_PADAS or any(len(pada) > MAX_PADA_LENGTH for pada in padas)


class ImportModel(BaseModel):
    """Refuse an unknown key, for example a key with a typing error.

    A key that starts with "_" is a note. The import ignores it.
    """

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def remove_notes(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if not str(key).startswith("_")}
        return data


class ImportPassage(ImportModel):
    ref: Ref
    chapter: int | None = None
    verse: int | None = None
    padas: Padas


class ImportTranslation(ImportModel):
    ref: Ref
    language: Annotated[Text, Field(max_length=10)]
    translator: Text
    text: Text


class ImportCommentary(ImportModel):
    ref: Ref
    commentator: Text
    school: Text
    language: Annotated[Text, Field(max_length=10)]
    text: Text


class ImportBody(ImportModel):
    # These keys tell the origin of a file. The import does not store them.
    label: str = ""
    source_url: str | list[str] = ""
    retrieved_at: str = ""
    licence_note: str = ""
    edition_code: str
    area: Area
    passages: list[ImportPassage] = []
    translations: list[ImportTranslation] = []
    commentaries: list[ImportCommentary] = []

    @model_validator(mode="after")
    def has_texts(self) -> Self:
        if not self.passages and not self.translations and not self.commentaries:
            raise ValueError("The import has no passages, no translations, and no commentaries.")
        return self


@dataclass
class ImportResult:
    passages: int
    translations: int
    commentaries: int
    # The item id of each new passage, by its ref.
    item_ids: dict[str, uuid.UUID] = field(default_factory=dict)


def make_text(padas: list[str]) -> tuple[str, str]:
    """Return the Devanagari text and its IAST form."""
    text_dev = " ".join(padas)
    return text_dev, sanscript.transliterate(text_dev, sanscript.DEVANAGARI, sanscript.IAST)


def writer_role(session: Session, actor: User) -> str | None:
    """Give the role of the actor that allows an import, or None. Superadmin comes first."""
    held = {role for role, _ in user_roles(session, actor)}
    return next((role for role in ("superadmin", "developer") if role in held), None)


def import_texts(session: Session, data: dict[str, Any], actor: User, role: str) -> ImportResult:
    try:
        body = ImportBody.model_validate(data)
    except ValidationError as error:
        detail = error.errors(include_url=False, include_context=False, include_input=False)
        raise AppError(
            422, "invalid_import", "The import data is not valid.", {"detail": detail}
        ) from error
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
        check_reference(session, edition.source_id, "passage", ref, to_key(text_dev))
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

    def passage_of(ref: str, owner: str) -> uuid.UUID:
        passage_item_id = refs.get(ref) or _existing_ref(session, edition.id, ref)
        if passage_item_id is None:
            raise AppError(422, "unknown_ref", f"A {owner} has an unknown ref.", {"ref": ref})
        return passage_item_id

    translations = []
    for entry in body.translations:
        key = text_key(entry.text)
        check_reference(session, edition.source_id, "translation", entry.ref, key)
        translations.append(
            Translation(
                item_id=uuid.uuid4(),
                passage_item_id=passage_of(entry.ref, "translation"),
                language=entry.language,
                translator=entry.translator,
                text=entry.text,
                key_norm=key,
                status="draft",
                version=1,
                created_by=actor.id,
            )
        )

    commentaries = []
    for note in body.commentaries:
        key = text_key(note.text)
        check_reference(session, edition.source_id, "commentary", note.ref, key)
        commentaries.append(
            Commentary(
                item_id=uuid.uuid4(),
                passage_item_id=passage_of(note.ref, "commentary"),
                commentator=note.commentator,
                school=note.school,
                language=note.language,
                text=note.text,
                key_norm=key,
                status="draft",
                version=1,
                created_by=actor.id,
            )
        )

    session.add_all([*passages, *translations, *commentaries])
    session.flush()
    new_rows: tuple[tuple[str, Sequence[PublicText]], ...] = (
        ("passage", passages),
        ("translation", translations),
        ("commentary", commentaries),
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
            "commentaries": len(commentaries),
            "passage_ids": [str(p.item_id) for p in passages],
            "translation_ids": [str(t.item_id) for t in translations],
            "commentary_ids": [str(c.item_id) for c in commentaries],
        },
    )
    return ImportResult(
        passages=len(passages),
        translations=len(translations),
        commentaries=len(commentaries),
        item_ids=refs,
    )


def _existing_ref(session: Session, edition_id: uuid.UUID, ref: str) -> uuid.UUID | None:
    """Return the item id of a passage with this ref that is not replaced and not deleted.

    A rejected passage keeps its ref, so an import cannot make a second passage with this ref.
    The author makes a new version of the rejected passage with an edit. The lock stops a delete
    of the passage until the end of the import.
    """
    return session.execute(
        select(Passage.item_id)
        .where(
            Passage.edition_id == edition_id,
            Passage.ref == ref,
            Passage.status.not_in(("replaced", *GONE_STATUSES)),
        )
        .order_by(Passage.version)
        .limit(1)
        .with_for_update(read=True)
    ).scalar_one_or_none()
