import threading
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DB_SESSION, quote_slot
from app.errors import NO_NUL, AppError
from app.modules.auth.models import User
from app.modules.quote.models import ConsentedAnswer
from app.modules.quote.ratelimit import check_rate, client_key, rate_limited_response
from app.modules.quote.service import EditionInfo, MatchResult, QuoteResult, check_quote
from app.modules.register.models import NOT_STATED, Edition, Source
from app.modules.releases.service import public_passages, public_translations
from app.modules.review.models import Approval, ReviewItem
from app.modules.search.embed import Embedder, get_embedder
from app.modules.texts.models import Passage, Translation
from app.modules.texts.reading import page_image_urls
from app.modules.users.service import API_KEY_HEADER, api_key_client

router = APIRouter(prefix="/api/v1", tags=["quote"])

MAX_TEXT = 1000
MAX_RAW_TEXT = 10000
CLIENT_LIMIT = 30
API_KEY_LIMIT = 120
WINDOW_SECONDS = 60
# The highest value of a Postgres integer.
MAX_INTEGER = 2**31 - 1
# Python runs one thread at a time. The second check works while the first one waits for Postgres.
# With 20 checks at the same time, 10 clients got 12 answers in each second. With 2, they got 15.
PARALLEL_CHECKS = 2
_turns = threading.BoundedSemaphore(PARALLEL_CHECKS)
DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")


class QuoteIn(BaseModel):
    text: str = Field(max_length=MAX_RAW_TEXT, pattern=NO_NUL)
    ui_language: Literal["en", "hi"] = "en"
    consent: bool = False


@dataclass(frozen=True)
class _Details:
    """The data of all the passages in an answer. One query reads each field."""

    editions: dict[uuid.UUID, tuple[Edition, Source]]
    translations: dict[tuple[uuid.UUID, str], Translation]
    approvers: dict[tuple[uuid.UUID, int], str]
    # The URL and the number of each public page image.
    pages: dict[uuid.UUID, list[tuple[str, int]]]

    def translation(self, passage: Passage, ui_language: str) -> Translation | None:
        """Give the translation in the language of the user, or else in English."""
        for language in (ui_language, "en"):
            row = self.translations.get((passage.item_id, language))
            if row is not None:
                return row
        return None


def _details(session: Session, passages: Sequence[Passage], ui_language: str) -> _Details:
    if not passages:
        return _Details({}, {}, {}, {})
    items = {passage.item_id for passage in passages}
    editions = session.execute(
        select(Edition, Source)
        .join(Source, Source.id == Edition.source_id)
        .where(Edition.id.in_({passage.edition_id for passage in passages}))
    )
    translations = session.execute(
        public_translations(session)
        .where(
            Translation.passage_item_id.in_(items), Translation.language.in_({ui_language, "en"})
        )
        .order_by(Translation.version)
    ).scalars()
    # The approver is the user whose latest approve decision is on the version.
    approvers = session.execute(
        select(ReviewItem.item_id, ReviewItem.version, User.display_name)
        .join(Approval, ReviewItem.id == Approval.review_item_id)
        .join(User, Approval.approver_id == User.id)
        .where(
            ReviewItem.item_type == "passage",
            ReviewItem.item_id.in_(items),
            Approval.decision == "approve",
        )
        .order_by(Approval.at)
    )
    # In each dict, a later row replaces an earlier row with the same key.
    return _Details(
        {edition.id: (edition, source) for edition, source in editions},
        {(row.passage_item_id, row.language): row for row in translations},
        {(item_id, version): name for item_id, version, name in approvers},
        page_image_urls(session, items),
    )


def _nameboard(source: Source, passage: Passage) -> dict[str, Any]:
    if passage.chapter is not None and passage.verse is not None:
        number = f"{passage.chapter}.{passage.verse}"
    else:
        # The ref starts with the code of the source. The title is also on the nameboard.
        number = passage.ref.removeprefix(source.code).strip()
    title_hi = source.title_dev if source.title_hi == NOT_STATED else source.title_hi
    local = number.translate(DEVANAGARI_DIGITS)
    return {
        "dev": f"{source.title_dev} {local}",
        "iast": f"{source.title_iast} {number}",
        "en": f"{source.title_en} {number}",
        "hi": f"{title_hi} {local}",
    }


def _result(details: _Details, match: MatchResult, ui_language: str) -> dict[str, Any]:
    passage = match.passage
    edition, source = details.editions[passage.edition_id]
    shown = details.translation(passage, ui_language)
    edition_data = {"code": edition.code, "title": edition.title, "year": edition.year}
    pages = details.pages[passage.item_id]
    return {
        "ref": passage.ref,
        "match_kind": match.match_kind,
        "matched_language": match.matched_language,
        "score": match.score,
        "nameboard": _nameboard(source, passage),
        "edition": edition_data,
        "padas": list(passage.padas),
        "comparison": [asdict(row) for row in match.comparison],
        "translation": (
            {"text": shown.text, "translator": shown.translator, "language": shown.language}
            if shown
            else None
        ),
        "credits": {
            "edition": edition.title,
            "translator": shown.translator if shown else NOT_STATED,
            "approver": details.approvers.get((passage.item_id, passage.version), NOT_STATED),
            "version": passage.version,
        },
        "page_images": [url for url, _ in pages],
        "page_numbers": [number for _, number in pages],
        "is_part": match.is_part,
        "typed_ref": match.typed_ref,
    }


def build_response(session: Session, result: QuoteResult, ui_language: str) -> dict[str, Any]:
    """Build the public response body from a quote result."""
    passages = [match.passage for match in result.all_results]
    details = _details(session, passages, ui_language)
    return {
        "verdict": result.verdict,
        "input_script": result.input_script,
        "editions_searched": [asdict(edition) for edition in result.editions_searched],
        "results": [_result(details, match, ui_language) for match in result.results],
        "input_too_short": result.input_too_short,
        "semantic_skipped": result.semantic_skipped,
        "compared_text": result.compared_text,
        "parts": [
            {
                "text": part.text,
                "verdict": part.verdict,
                "input_script": part.input_script,
                "input_too_short": part.input_too_short,
                "compared_text": part.compared_text,
                "results": [_result(details, match, ui_language) for match in part.results],
            }
            for part in result.parts
        ],
    }


def _rate_check(request: Request, session: Session) -> JSONResponse | None:
    """Count the request. Return a 429 response when over the limit, else None.

    A request with an invalid X-API-Key uses the limit of the client. Then it raises 401.
    """
    key, limit = "quote:" + client_key(request), CLIENT_LIMIT
    invalid: AppError | None = None
    if API_KEY_HEADER in request.headers:
        try:
            row = api_key_client(request, session)
            key, limit = f"quote:apikey:{row.id}", API_KEY_LIMIT
        except AppError as error:
            invalid = error
    if check_rate(key, limit=limit, window_seconds=WINDOW_SECONDS):
        if invalid is not None:
            raise invalid
        return None
    # Return the response. A raised error would roll back the count.
    return rate_limited_response(WINDOW_SECONDS)


class _WithoutTurn:
    """Give the turn of this thread to a different one while the model works."""

    def __init__(self, embedder: Embedder) -> None:
        self.embedder = embedder

    def embed(self, texts: list[str]) -> list[list[float]]:
        _turns.release()
        try:
            return self.embedder.embed(texts)
        finally:
            _turns.acquire()


# The slot for a quote comes before the slot and the connection of get_session.
@router.post(
    "/quote/check",
    response_model=None,
    dependencies=[Depends(quote_slot, scope="function")],
)
def quote_check(
    body: QuoteIn,
    request: Request,
    session: Session = DB_SESSION,
    embedder: Embedder = Depends(get_embedder),
) -> dict[str, Any] | JSONResponse:
    text = body.text.strip()
    if not 1 <= len(text) <= MAX_TEXT:
        raise AppError(422, "invalid_text", f"Give text of 1 to {MAX_TEXT} characters.")
    limited = _rate_check(request, session)
    if limited is not None:
        return limited
    with _turns:
        result = check_quote(session, text, _WithoutTurn(embedder))
        response = build_response(session, result, body.ui_language)
    if result.semantic_skipped:
        request.app.state.model_loader.request()
    if body.consent:
        session.add(
            ConsentedAnswer(
                query=text,
                ui_language=body.ui_language,
                verdict=result.verdict,
                refs=list(dict.fromkeys(match.passage.ref for match in result.all_results)),
            )
        )
    return response


@router.get("/passages/public/{source_code}/{chapter}/{verse}", response_model=None)
def public_passage(
    source_code: Annotated[str, Path(pattern=NO_NUL)],
    chapter: Annotated[int, Path(ge=0, le=MAX_INTEGER)],
    verse: Annotated[int, Path(ge=0, le=MAX_INTEGER)],
    request: Request,
    ui_language: Literal["en", "hi"] = "en",
    session: Session = DB_SESSION,
) -> dict[str, Any] | JSONResponse:
    limited = _rate_check(request, session)
    if limited is not None:
        return limited
    row = session.execute(
        public_passages(session)
        .add_columns(Edition)
        .join(Edition, Edition.id == Passage.edition_id)
        .join(Source, Source.id == Edition.source_id)
        .where(Source.code == source_code, Passage.chapter == chapter, Passage.verse == verse)
        .order_by(Edition.code)
        .limit(1)
    ).first()
    if row is None:
        raise AppError(404, "not_found", "The passage is not in the public editions.")
    passage, edition = row
    result = QuoteResult(
        "found",
        "latin",
        [MatchResult(passage, None, 100.0, "reference", [])],
        [EditionInfo(edition.code, edition.title, edition.year)],
    )
    return build_response(session, result, ui_language)
