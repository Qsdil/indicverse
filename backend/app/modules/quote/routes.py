from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.errors import AppError
from app.modules.auth.models import User
from app.modules.quote.models import ConsentedAnswer
from app.modules.quote.ratelimit import check_rate, client_key, rate_limited_response
from app.modules.quote.service import EditionInfo, MatchResult, QuoteResult, check_quote
from app.modules.register.models import NOT_STATED, Edition, Source
from app.modules.releases.service import public_passages, public_translations
from app.modules.review.models import Approval, ReviewItem
from app.modules.search.embed import Embedder, get_embedder
from app.modules.texts.models import Passage, Translation
from app.modules.users.service import API_KEY_HEADER, api_key_client

router = APIRouter(prefix="/api/v1", tags=["quote"])

MAX_TEXT = 1000
MAX_RAW_TEXT = 10000
CLIENT_LIMIT = 30
API_KEY_LIMIT = 120
WINDOW_SECONDS = 60
DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")


class QuoteIn(BaseModel):
    text: str = Field(max_length=MAX_RAW_TEXT)
    ui_language: Literal["en", "hi"] = "en"
    consent: bool = False


def _translation(session: Session, passage: Passage, ui_language: str) -> Translation | None:
    for language in dict.fromkeys((ui_language, "en")):
        row = session.execute(
            public_translations(session)
            .where(Translation.passage_item_id == passage.item_id, Translation.language == language)
            .order_by(Translation.version.desc())
            .limit(1)
        ).scalar_one_or_none()
        if row is not None:
            return row
    return None


def _approver(session: Session, passage: Passage) -> str:
    """Give the display name of the user whose latest approve decision is on this version."""
    name = session.execute(
        select(User.display_name)
        .join(Approval, Approval.approver_id == User.id)
        .join(ReviewItem, ReviewItem.id == Approval.review_item_id)
        .where(
            ReviewItem.item_type == "passage",
            ReviewItem.item_id == passage.item_id,
            ReviewItem.version == passage.version,
            Approval.decision == "approve",
        )
        .order_by(Approval.at.desc())
        .limit(1)
    ).scalar_one_or_none()
    return name or NOT_STATED


def _nameboard(source: Source, passage: Passage) -> dict[str, Any]:
    if passage.chapter is not None and passage.verse is not None:
        number = f"{passage.chapter}.{passage.verse}"
    else:
        number = passage.ref
    title_hi = source.title_dev if source.title_hi == NOT_STATED else source.title_hi
    local = number.translate(DEVANAGARI_DIGITS)
    return {
        "dev": f"{source.title_dev} {local}",
        "iast": f"{source.title_iast} {number}",
        "en": f"{source.title_en} {number}",
        "hi": f"{title_hi} {local}",
    }


def _result(session: Session, match: MatchResult, ui_language: str) -> dict[str, Any]:
    passage = match.passage
    edition = session.get_one(Edition, passage.edition_id)
    source = session.get_one(Source, edition.source_id)
    shown = _translation(session, passage, ui_language)
    edition_data = {"code": edition.code, "title": edition.title, "year": edition.year}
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
            "approver": _approver(session, passage),
            "version": passage.version,
        },
        "page_image_url": None,
        "is_part": match.is_part,
        "typed_ref": match.typed_ref,
    }


def build_response(session: Session, result: QuoteResult, ui_language: str) -> dict[str, Any]:
    """Build the public response body from a quote result."""
    return {
        "verdict": result.verdict,
        "input_script": result.input_script,
        "editions_searched": [asdict(edition) for edition in result.editions_searched],
        "results": [_result(session, match, ui_language) for match in result.results],
        "input_too_short": result.input_too_short,
        "compared_text": result.compared_text,
        "parts": [
            {
                "text": part.text,
                "verdict": part.verdict,
                "input_script": part.input_script,
                "input_too_short": part.input_too_short,
                "compared_text": part.compared_text,
                "results": [_result(session, match, ui_language) for match in part.results],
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


@router.post("/quote/check", response_model=None)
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
    result = check_quote(session, text, embedder)
    response = build_response(session, result, body.ui_language)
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
    source_code: str,
    chapter: int,
    verse: int,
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
