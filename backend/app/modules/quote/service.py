import logging
import uuid
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz
from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session

from app.modules.quote.compare import ComparisonRow, compare_rows
from app.modules.quote.params import QuoteParams, get_params
from app.modules.register.models import Edition, Source
from app.modules.releases.service import public_passages, public_translations
from app.modules.search.embed import DIMENSIONS, Embedder
from app.modules.search.letters import is_part, is_word_part
from app.modules.search.normalize import detect_script, text_key, to_key
from app.modules.search.reference import parse_reference, remove_reference
from app.modules.texts.models import Passage, Translation

log = logging.getLogger(__name__)

Verdict = Literal["found", "close_match", "not_found"]
MatchKind = Literal["reference", "exact", "chars", "translation", "semantic"]

EXACT_LIMIT = 20
# Ruling R30: the SQL step must not remove a row that the character score accepts. A short
# extract with wrong letters had a word similarity of 0.1 and a rank of 37 (10,000 verses).
WORD_SIMILARITY_MIN = 0.1
FUZZY_LIMIT = 50
SEMANTIC_LIMIT = 5
FOUND_LIMIT = 5
CLOSE_LIMIT = 3
# The highest score of a text that has a different letter or word.
MAX_DIFFERENT_SCORE = 99.9


@dataclass(frozen=True)
class EditionInfo:
    code: str
    title: str
    year: int | None


@dataclass(frozen=True)
class MatchResult:
    passage: Passage
    translation: Translation | None
    score: float
    match_kind: MatchKind
    comparison: list[ComparisonRow]


@dataclass(frozen=True)
class QuoteResult:
    verdict: Verdict
    input_script: str
    results: list[MatchResult]
    editions_searched: list[EditionInfo]
    # True when the key is too short for a close_match (Ruling R26).
    input_too_short: bool = False


@dataclass(frozen=True)
class _Candidate:
    result: MatchResult
    found: bool
    close: bool


def _score(needle: str, stored: str, same: bool) -> float:
    """Give 100 only for a text with the same letters and words (Rulings R38 and R39).

    The search keys join some letters, so equal keys alone give less than 100.
    """
    if same:
        return 100.0
    if len(needle) <= len(stored):
        score = fuzz.partial_ratio(needle, stored)
    else:
        score = fuzz.ratio(needle, stored)
    return min(score, MAX_DIFFERENT_SCORE)


def _editions_searched(session: Session) -> list[EditionInfo]:
    public_editions = public_passages(session).with_only_columns(Passage.edition_id)
    rows = session.execute(
        select(Edition.code, Edition.title, Edition.year)
        .where(Edition.id.in_(public_editions))
        .order_by(Edition.code)
    )
    return [EditionInfo(code, title, year) for code, title, year in rows]


def _reference_passage(session: Session, text: str) -> Passage | None:
    parsed = parse_reference(session, text)
    if parsed is None:
        return None
    return session.execute(
        public_passages(session)
        .join(Edition, Edition.id == Passage.edition_id)
        .join(Source, Source.id == Edition.source_id)
        .where(
            Source.code == parsed.source_code,
            Passage.chapter == parsed.chapter,
            Passage.verse == parsed.verse,
        )
        .order_by(Edition.code)
        .limit(1)
    ).scalar_one_or_none()


def _exact_passages(session: Session, key: str) -> list[Passage]:
    # contains() with autoescape escapes %, _ and the escape character. The GIN trigram
    # index supports this LIKE.
    return list(
        session.execute(
            public_passages(session)
            .where(Passage.key_slp1.contains(key, autoescape=True))
            .order_by(func.length(Passage.key_slp1), Passage.ref)
            .limit(EXACT_LIMIT)
        ).scalars()
    )


def _set_trigram_limit(session: Session) -> None:
    """Set the limit of the <% operator for the current transaction only."""
    session.execute(
        select(func.set_config("pg_trgm.word_similarity_threshold", str(WORD_SIMILARITY_MIN), True))
    )


def _fuzzy_rows(session: Session, base, column, key: str, order_column) -> list:
    """Return the top rows by trigram similarity. The GIN trigram index supports both tests.

    word_similarity (<%) finds a part of a stored text (Ruling R24).
    similarity (%) finds a stored text that is shorter than the input.
    """
    word_sim = func.word_similarity(key, column)
    full_sim = func.similarity(column, key)
    return list(
        session.execute(
            base.where(or_(literal(key).op("<%")(column), column.op("%")(key)))
            .order_by(func.greatest(word_sim, full_sim).desc(), order_column)
            .limit(FUZZY_LIMIT)
        ).scalars()
    )


def _passage_of(session: Session, translation: Translation) -> Passage | None:
    return session.execute(
        public_passages(session).where(Passage.item_id == translation.passage_item_id).limit(1)
    ).scalar_one_or_none()


def _char_candidates(
    session: Session, text: str, key: str, params: QuoteParams
) -> list[_Candidate]:
    exact = _exact_passages(session, key)
    fuzzy = _fuzzy_rows(session, public_passages(session), Passage.key_slp1, key, Passage.ref)
    long_enough = len(key) >= params.min_found_key_len
    out = []
    seen: set[uuid.UUID] = set()
    for passage in exact + fuzzy:
        if passage.id in seen:
            continue
        seen.add(passage.id)
        same = is_part(text, passage.text_dev)
        score = _score(key, passage.key_slp1, same)
        found = long_enough and score >= params.found_ratio
        close = len(key) >= params.min_close_key_len and score >= params.close_ratio
        if not (found or close):
            continue
        result = MatchResult(
            passage=passage,
            translation=None,
            score=score,
            match_kind="exact" if same else "chars",
            comparison=compare_rows(text, passage.padas),
        )
        out.append(_Candidate(result, found, close))
    return out


def _translation_candidates(session: Session, text: str, params: QuoteParams) -> list[_Candidate]:
    key = text_key(text)
    if not key:
        return []
    rows = _fuzzy_rows(
        session, public_translations(session), Translation.key_norm, key, Translation.id
    )
    out = []
    for translation in rows:
        same = is_word_part(text, translation.text)
        score = _score(key, translation.key_norm, same)
        found = score >= params.translation_found_ratio and len(key) >= params.translation_min_len
        close = score >= params.close_ratio
        if not (found or close):
            continue
        passage = _passage_of(session, translation)
        if passage is None:
            continue
        result = MatchResult(passage, translation, score, "translation", [])
        out.append(_Candidate(result, found, close))
    return out


def _embed(text: str, embedder: Embedder) -> list[float] | None:
    try:
        vectors = embedder.embed([text])
    except Exception as error:
        log.warning("Semantic step skipped: the embedder failed: %s", error)
        return None
    if len(vectors) != 1 or len(vectors[0]) != DIMENSIONS:
        log.warning("Semantic step skipped: the embedder gave a wrong vector.")
        return None
    return vectors[0]


def _semantic_candidates(
    session: Session, text: str, embedder: Embedder, params: QuoteParams
) -> list[_Candidate]:
    """Find rows near the input meaning. A semantic hit can only give close_match."""
    vector = _embed(text, embedder)
    if vector is None:
        return []
    out = []
    for model, base in (
        (Passage, public_passages(session)),
        (Translation, public_translations(session)),
    ):
        distance = model.embedding.cosine_distance(vector)
        rows = session.execute(
            base.add_columns((1 - distance).label("similarity"))
            .where(model.embedding.is_not(None))
            .order_by(distance, model.id)
            .limit(SEMANTIC_LIMIT)
        ).all()
        for row, similarity in rows:
            if similarity < params.semantic_min:
                continue
            if model is Passage:
                passage, translation = row, None
            else:
                passage, translation = _passage_of(session, row), row
                if passage is None:
                    continue
            # Use the same 0-100 scale as the character scores.
            result = MatchResult(passage, translation, similarity * 100, "semantic", [])
            out.append(_Candidate(result, found=False, close=True))
    return out


def _best_per_passage(results: list[MatchResult], limit: int) -> list[MatchResult]:
    best: dict[uuid.UUID, MatchResult] = {}
    for result in results:
        current = best.get(result.passage.item_id)
        if current is None or result.score > current.score:
            best[result.passage.item_id] = result
    ordered = sorted(best.values(), key=lambda r: (-r.score, r.passage.ref))
    return ordered[:limit]


def check_quote(session: Session, text: str, embedder: Embedder) -> QuoteResult:
    """Find a quote in the public passages and translations. Give one of three verdicts."""
    passage = _reference_passage(session, text)
    # The reference is not a part of the quote. Each other word is.
    text = remove_reference(session, text)
    script = detect_script(text)
    editions = _editions_searched(session)

    if passage is not None:
        result = MatchResult(passage, None, 100.0, "reference", [])
        return QuoteResult("found", script, [result], editions)

    key = to_key(text)
    if not key:
        return QuoteResult("not_found", script, [], editions, input_too_short=True)

    params = get_params(session)
    if len(key) < params.min_close_key_len:
        # A short key is part of too many verses. Do no further steps (Ruling R26).
        return QuoteResult("not_found", script, [], editions, input_too_short=True)
    _set_trigram_limit(session)
    candidates = _char_candidates(session, text, key, params)
    candidates += _translation_candidates(session, text, params)
    found = [c.result for c in candidates if c.found]
    if found:
        return QuoteResult("found", script, _best_per_passage(found, FOUND_LIMIT), editions)

    candidates += _semantic_candidates(session, text, embedder, params)
    close = [c.result for c in candidates if c.close]
    if close:
        return QuoteResult("close_match", script, _best_per_passage(close, CLOSE_LIMIT), editions)
    return QuoteResult("not_found", script, [], editions)
