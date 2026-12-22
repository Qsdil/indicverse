"""The data of the reader, and the page images that the public can see."""

import re
import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import ColumnElement, Select, func, literal, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.modules.intake.models import Page
from app.modules.register.models import Edition, SourceFile
from app.modules.releases.service import public_passages, signed_passages
from app.modules.texts.models import Commentary, Passage, PassagePage, Translation

PAGE_IMAGE_URL = "/api/v1/public/page-images/"
# The highest value of a Postgres integer. A passage with no number comes after all the numbers.
MAX_INTEGER = 2**31 - 1
_KEY = re.compile(
    r"(-?[0-9]{1,10})\.(-?[0-9]{1,10})\.([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
)

type Key = tuple[int, int, uuid.UUID]


@dataclass(frozen=True)
class ReadingPart:
    """Some passages of an edition. Each dict has the passage item as its key."""

    passages: list[Passage]
    translations: defaultdict[uuid.UUID, list[Translation]]
    commentaries: defaultdict[uuid.UUID, list[Commentary]]
    pages: defaultdict[uuid.UUID, list[tuple[uuid.UUID, int]]]
    next: str | None


def _latest[Row: (Passage, Translation, Commentary)](
    model: type[Row], condition: ColumnElement[bool]
) -> Select[Row]:
    """Select the latest approved or released version of each item."""
    latest = (
        select(model.id)
        .ext(distinct_on(model.item_id))
        .where(model.status.in_(("approved", "released")), condition)
        .order_by(model.item_id, model.version.desc())
    )
    return select(model).where(model.id.in_(latest))


def _write_key(row: Passage) -> str:
    chapter, verse = (MAX_INTEGER if n is None else n for n in (row.chapter, row.verse))
    return f"{chapter}.{verse}.{row.item_id}"


def _read_key(value: str) -> Key:
    match = _KEY.fullmatch(value)
    if match is not None:
        chapter, verse = int(match[1]), int(match[2])
        if max(abs(chapter), abs(verse)) <= MAX_INTEGER:
            return chapter, verse, uuid.UUID(match[3])
    raise AppError(422, "invalid_after", "The value of after is not correct.")


def read_edition(
    session: Session,
    edition_code: str,
    chapter: int | None,
    verse: int | None,
    after: str | None,
    limit: int,
) -> ReadingPart:
    """Give the passages after a key, in the order of chapter, verse, and item.

    The key is the place of the last passage. It is not a count. So a new passage between two
    requests does not move the other passages.
    With a chapter only, the answer has this chapter only. With a chapter and a verse, the answer
    starts at this verse and continues into the later chapters.
    """
    if verse is not None and chapter is None:
        raise AppError(422, "invalid_verse", "A verse needs a chapter.")
    edition_id = None
    # PostgreSQL refuses a text with U+0000.
    if "\x00" not in edition_code:
        edition_id = session.execute(
            select(Edition.id).where(Edition.code == edition_code)
        ).scalar_one_or_none()
    if edition_id is None:
        raise AppError(404, "not_found", "The edition does not exist.")
    numbers = (
        func.coalesce(Passage.chapter, MAX_INTEGER),
        func.coalesce(Passage.verse, MAX_INTEGER),
    )
    place = tuple_(*numbers, Passage.item_id)
    query = _latest(Passage, Passage.edition_id == edition_id)
    if verse is not None:
        query = query.where(tuple_(*numbers) >= tuple_(literal(chapter), literal(verse)))
    elif chapter is not None:
        query = query.where(Passage.chapter == chapter)
    if after is not None:
        query = query.where(place > _read_key(after))
    # One more row tells if there is a next page.
    found = list(session.execute(query.order_by(*place.clauses).limit(limit + 1)).scalars())
    passages = found[:limit]
    items = [row.item_id for row in passages]

    translations: defaultdict[uuid.UUID, list[Translation]] = defaultdict(list)
    for translation in session.execute(
        _latest(Translation, Translation.passage_item_id.in_(items)).order_by(
            Translation.language, Translation.translator, Translation.item_id
        )
    ).scalars():
        translations[translation.passage_item_id].append(translation)
    commentaries: defaultdict[uuid.UUID, list[Commentary]] = defaultdict(list)
    for commentary in session.execute(
        _latest(Commentary, Commentary.passage_item_id.in_(items)).order_by(
            Commentary.language, Commentary.commentator, Commentary.item_id
        )
    ).scalars():
        commentaries[commentary.passage_item_id].append(commentary)
    pages: defaultdict[uuid.UUID, list[tuple[uuid.UUID, int]]] = defaultdict(list)
    for item_id, page_id, number in session.execute(
        select(PassagePage.passage_item_id, Page.id, Page.number)
        .join(Page, Page.id == PassagePage.page_id)
        .where(PassagePage.passage_item_id.in_(items))
        .order_by(PassagePage.position, Page.id)
    ):
        pages[item_id].append((page_id, number))
    more = len(found) > limit
    return ReadingPart(
        passages, translations, commentaries, pages, _write_key(passages[-1]) if more else None
    )


def _image_file(page: Page) -> Path | None:
    """Give the place of the original image, or None if it is not a file in the storage folder."""
    storage = Path(get_settings().storage_dir).resolve()
    path = (storage / page.image_path).resolve()
    return path if path.is_relative_to(storage) and path.is_file() else None


def _public_images(
    session: Session, condition: ColumnElement[bool]
) -> list[tuple[uuid.UUID, Page, Path]]:
    """Give the passage item, the page, and the image file of each public page.

    This is the only rule for a public page image. The edition of the page must be the edition of
    the passage, and it must permit the images. The passage must be released, and the signature of
    its release must be correct now. The signed manifest must have the link from the passage to
    the page, so a new row in passage_pages makes no page public. The function uses two queries.
    """
    rows = session.execute(
        public_passages(session)
        .add_columns(Page, PassagePage.position)
        .join(PassagePage, PassagePage.passage_item_id == Passage.item_id)
        .join(Page, Page.id == PassagePage.page_id)
        .join(SourceFile, SourceFile.id == Page.file_id)
        .join(Edition, Edition.id == SourceFile.edition_id)
        .where(
            Edition.id == Passage.edition_id,
            Edition.show_page_images.is_(True),
            condition,
        )
        .order_by(PassagePage.position, Page.id)
    ).all()
    signed = signed_passages(session, {passage for passage, _, _ in rows})
    return [
        (passage.item_id, page, path)
        for passage, page, position in rows
        if (str(page.id), position) in signed.get(passage.id, ())
        and (path := _image_file(page)) is not None
    ]


def public_page_image(session: Session, page_id: str) -> Path:
    """Give the image file of a public page. Each other page gives the same error."""
    try:
        images = _public_images(session, Page.id == uuid.UUID(page_id))
    except ValueError:
        images = []
    if not images:
        raise AppError(404, "not_found", "The page image does not exist.")
    return images[0][2]


def page_image_urls(
    session: Session, passage_item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[str, int]]]:
    """Give the URL and the page number of each public page image of each passage item.

    The pages have the order of the text. An item with no public image has an empty list.
    The number of queries is constant.
    """
    urls: dict[uuid.UUID, list[tuple[str, int]]] = {item_id: [] for item_id in passage_item_ids}
    if urls:
        for item_id, page, _ in _public_images(session, Passage.item_id.in_(urls)):
            urls[item_id].append((f"{PAGE_IMAGE_URL}{page.id}", page.number))
    return urls
