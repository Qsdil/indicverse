import logging
import uuid
from dataclasses import dataclass, field, replace
from itertools import combinations
from typing import Literal

from sqlalchemy import Select, func, literal, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.modules.quote.compare import ComparisonRow, compare_rows
from app.modules.quote.params import QuoteParams, get_params
from app.modules.quote.parts import (
    Part,
    StoredText,
    UserText,
    divide,
    find_headings,
    hide,
    open_quote,
    similarity,
)
from app.modules.quote.speakers import is_speaker_line, same_speaker
from app.modules.register.models import Edition, Source
from app.modules.releases.service import public_passages, public_translations
from app.modules.search.embed import DIMENSIONS, Embedder
from app.modules.search.letters import Span, has_letter, plain_letters, word_span
from app.modules.search.normalize import compared_part, detect_script
from app.modules.search.reference import (
    TypedRef,
    find_references,
    parse_reference,
    strip_reference,
)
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
# The number of stored texts that can contain the lines of one paste.
CONTAINING_LIMIT = 200
# The last nasal of a line can be a different letter in the stored key.
NASALS = "mnMNYR"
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
    # The place of the quote in the stored text. It is None if a letter is different.
    span: Span | None = None
    # A reference that the user typed, if it is not the reference of this verse (Ruling R43).
    typed_ref: str | None = None

    @property
    def is_part(self) -> bool:
        """Tell if the quote is an exact part of the stored text, and not all of it."""
        return self.span is not None and not (self.span.at_start and self.span.at_end)

    @property
    def matched_language(self) -> str | None:
        """Give the language of the translation that matched. It is None for the Sanskrit text."""
        return self.translation.language if self.translation is not None else None


@dataclass(frozen=True)
class QuotePart:
    """One part of a paste. A permitted speaker line is found, but it has no results."""

    text: str
    verdict: Verdict
    input_script: str
    results: list[MatchResult]
    input_too_short: bool = False
    # The same meaning as in QuoteResult.
    compared_text: str | None = None


@dataclass(frozen=True)
class QuoteResult:
    verdict: Verdict
    input_script: str
    results: list[MatchResult]
    editions_searched: list[EditionInfo]
    # True when the key is too short for a close_match (Ruling R26).
    input_too_short: bool = False
    # Empty if the text was checked as one text. Else results is empty (Ruling R44).
    parts: list[QuotePart] = field(default_factory=list)
    # The part of the text that the system compared with the Sanskrit text, if the text has also
    # letters of a different script. It is None if the system compared all the text.
    compared_text: str | None = None

    @property
    def all_results(self) -> list[MatchResult]:
        return [*self.results, *(result for part in self.parts for result in part.results)]


@dataclass(frozen=True)
class _Candidate:
    result: MatchResult
    found: bool
    close: bool


def _score(needle: str, stored: str, same: bool) -> float:
    """Give 100 only for a text with the same letters and words (Rulings R38 and R39).

    The search keys join some letters, so equal keys alone give less than 100.
    """
    return 100.0 if same else min(similarity(needle, stored), MAX_DIFFERENT_SCORE)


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


def _fuzzy_rows[Row](
    session: Session,
    base: Select[Row],
    column: InstrumentedAttribute[str],
    key: str,
    order_column: InstrumentedAttribute[str] | InstrumentedAttribute[uuid.UUID],
) -> list[Row]:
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


def _stored_verse(passage: Passage) -> StoredText:
    return StoredText(passage.item_id, passage.key_slp1, padas=tuple(passage.padas), row=passage)


def _char_candidates(session: Session, user: UserText, params: QuoteParams) -> list[_Candidate]:
    key = user.key
    exact = _exact_passages(session, key)
    fuzzy = _fuzzy_rows(session, public_passages(session), Passage.key_slp1, key, Passage.ref)
    long_enough = len(key) >= params.min_found_key_len
    out = []
    seen: set[uuid.UUID] = set()
    for passage in exact + fuzzy:
        if passage.id in seen:
            continue
        seen.add(passage.id)
        span = _stored_verse(passage).span(user)
        same = span is not None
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
            comparison=compare_rows(user.text, passage.padas),
            span=span,
        )
        out.append(_Candidate(result, found, close))
    return out


def _translation_candidates(
    session: Session, user: UserText, params: QuoteParams
) -> list[_Candidate]:
    key = user.word_key
    if not key:
        return []
    rows = _fuzzy_rows(
        session, public_translations(session), Translation.key_norm, key, Translation.id
    )
    out = []
    for translation in rows:
        span = word_span(user.text, translation.text)
        score = _score(key, translation.key_norm, span is not None)
        found = score >= params.translation_found_ratio and len(key) >= params.translation_min_len
        close = score >= params.close_ratio
        if not (found or close):
            continue
        passage = _passage_of(session, translation)
        if passage is None:
            continue
        result = MatchResult(passage, translation, score, "translation", [], span)
        out.append(_Candidate(result, found, close))
    return out


def _embed(texts: list[str], embedder: Embedder) -> list[list[float] | None]:
    """Get the vectors of all the texts in one batch. An error gives no vectors."""
    if not texts:
        return []
    nothing: list[list[float] | None] = [None] * len(texts)
    try:
        vectors = embedder.embed(texts)
    except Exception as error:
        log.warning("Semantic step skipped: the embedder failed: %s", error)
        return nothing
    if len(vectors) != len(texts) or any(len(vector) != DIMENSIONS for vector in vectors):
        log.warning("Semantic step skipped: the embedder gave a wrong vector.")
        return nothing
    return list(vectors)


@dataclass(frozen=True)
class NearText:
    """A public text and its similarity to a vector, from -1 to 1."""

    passage: Passage
    translation: Translation | None
    similarity: float


def nearest_texts(session: Session, vector: list[float]) -> list[NearText]:
    """Find the public passages and translations that are the nearest to a vector."""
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
        for row, nearness in rows:
            translation = None if model is Passage else row
            passage = row if translation is None else _passage_of(session, translation)
            if passage is not None:
                out.append(NearText(passage, translation, nearness))
    return out


def _semantic_candidates(
    session: Session, vector: list[float] | None, params: QuoteParams
) -> list[_Candidate]:
    """Find rows near the input meaning. A semantic hit can only give close_match."""
    if vector is None:
        return []
    return [
        # Use the same 0-100 scale as the character scores.
        _Candidate(
            MatchResult(near.passage, near.translation, near.similarity * 100, "semantic", []),
            found=False,
            close=True,
        )
        for near in nearest_texts(session, vector)
        # A value that is not a number is not more than the limit.
        if near.similarity >= params.semantic_min
    ]


def _source_code(session: Session, passage: Passage) -> str:
    edition = session.get_one(Edition, passage.edition_id)
    return session.get_one(Source, edition.source_id).code


def _agrees(session: Session, passage: Passage, typed: TypedRef) -> bool:
    return typed.includes(_source_code(session, passage), passage.chapter, passage.verse)


@dataclass
class _Check:
    """The result of the steps that do not need the embedder, for one text."""

    text: str
    script: str
    typed: list[TypedRef] = field(default_factory=list)
    reference: MatchResult | None = None
    too_short: bool = False
    candidates: list[_Candidate] = field(default_factory=list)

    @property
    def found(self) -> list[MatchResult]:
        if self.reference is not None:
            return [self.reference]
        return [c.result for c in self.candidates if c.found]

    @property
    def is_located(self) -> bool:
        return self.reference is not None or bool(self.candidates)

    @property
    def needs_vector(self) -> bool:
        return not self.found and not self.too_short


def _check_text(session: Session, text: str, params: QuoteParams) -> _Check:
    """Check one text with the strict rules."""
    passage = _reference_passage(session, text)
    # The reference is not a part of the quote. Each other word is.
    text, typed = strip_reference(session, text)
    check = _Check(text, detect_script(text), typed)
    if passage is not None:
        check.reference = MatchResult(passage, None, 100.0, "reference", [])
        return check
    user = UserText(text)
    if len(user.key) < params.min_close_key_len:
        # A short key is part of too many verses. Do no further steps (Ruling R26).
        check.too_short = True
        return check
    check.candidates = _char_candidates(session, user, params)
    check.candidates += _translation_candidates(session, user, params)
    return check


def _best_per_passage(
    session: Session, results: list[MatchResult], limit: int, typed: list[TypedRef]
) -> list[MatchResult]:
    """Give the best result of each passage. Compare each passage with the typed references."""
    best: dict[uuid.UUID, MatchResult] = {}
    for result in results:
        current = best.get(result.passage.item_id)
        if current is None or result.score > current.score:
            best[result.passage.item_id] = result

    def wrong(result: MatchResult) -> list[TypedRef]:
        return [one for one in typed if not _agrees(session, result.passage, one)]

    # Some verses have the same words. The verse that the user typed is the first one.
    ordered = sorted(
        best.values(), key=lambda r: (-r.score, len(wrong(r)) if typed else 0, r.passage.ref)
    )
    if not ordered or not wrong(ordered[0]):
        return ordered[:limit]
    return [
        replace(result, typed_ref=bad[0].label) if (bad := wrong(result)) else result
        for result in ordered[:limit]
    ]


def _finish(
    session: Session, check: _Check, vector: list[float] | None, params: QuoteParams
) -> tuple[Verdict, list[MatchResult]]:
    if check.reference is not None:
        return "found", [check.reference]
    if check.found:
        return "found", _best_per_passage(session, check.found, FOUND_LIMIT, check.typed)
    close = [c.result for c in check.candidates if c.close]
    # A semantic result has no comparison. It must not replace a character result.
    located = {result.passage.item_id for result in close}
    close += [
        c.result
        for c in _semantic_candidates(session, vector, params)
        if c.result.passage.item_id not in located
    ]
    if close:
        return "close_match", _best_per_passage(session, close, CLOSE_LIMIT, check.typed)
    return "not_found", []


def _compared_text(check: _Check, results: list[MatchResult]) -> str | None:
    """Give the part of the text that the Sanskrit comparison used, if it did not use all of it.

    The other steps, for example the comparison with a translation, use all the text.
    """
    if any(result.match_kind in ("exact", "chars") for result in results):
        return compared_part(check.text)
    return None


class _DatabaseMatcher:
    """Answer the questions of the division from the public texts."""

    def __init__(self, session: Session, params: QuoteParams) -> None:
        self.session = session
        self.params = params
        self.close_ratio = params.close_ratio
        self.checks: dict[str, _Check] = {}

    def check(self, text: str) -> _Check:
        if text not in self.checks:
            self.checks[text] = _check_text(self.session, text, self.params)
        return self.checks[text]

    def containing(self, texts: list[UserText]) -> list[StoredText]:
        session, size = self.session, self.params.min_close_key_len
        keys = {text.key[:-1] if text.key[-1:] in NASALS else text.key for text in texts}
        tests = [
            Passage.key_slp1.contains(key, autoescape=True)
            for key in sorted(keys)
            if len(key) >= size
        ]
        out = []
        if tests:
            query = public_passages(session).where(or_(*tests)).order_by(Passage.ref)
            rows = session.execute(query.limit(CONTAINING_LIMIT)).scalars()
            out += [_stored_verse(passage) for passage in rows]
        tests = [
            Translation.key_norm.contains(key, autoescape=True)
            for key in sorted({text.word_key for text in texts})
            if len(key) >= size
        ]
        if tests:
            translations = public_translations(session).where(or_(*tests)).order_by(Translation.id)
            for row in session.execute(translations.limit(CONTAINING_LIMIT)).scalars():
                passage = _passage_of(session, row)
                if passage is not None:
                    out.append(
                        StoredText(passage.item_id, row.key_norm, translation=row.text, row=passage)
                    )
        return out

    def similar_verses(self, text: UserText) -> list[StoredText]:
        rows = _fuzzy_rows(
            self.session, public_passages(self.session), Passage.key_slp1, text.key, Passage.ref
        )
        return [_stored_verse(passage) for passage in rows]

    def is_long(self, stored: StoredText, text: UserText) -> bool:
        if stored.translation is None:
            return len(text.key) >= self.params.min_found_key_len
        return len(text.word_key) >= self.params.translation_min_len

    def best_verse(self, text: str) -> StoredText | None:
        check = self.check(text)
        results = check.found or [c.result for c in check.candidates if c.close]
        best = _best_per_passage(self.session, results, 1, check.typed)
        return _stored_verse(best[0].passage) if best else None

    def agrees(self, stored: StoredText, typed: TypedRef) -> bool:
        assert isinstance(stored.row, Passage)  # This class always gives the row.
        return _agrees(self.session, stored.row, typed)


def _permits_speaker(session: Session, line: str, passage: Passage) -> bool:
    """Tell if the edition has this speaker for the verse.

    The speaker is in the verse, or in the last speaker line before it. All the verses between
    them must be there.
    """
    if is_speaker_line(passage.padas[0]):
        return same_speaker(line, passage.padas[0])
    if passage.chapter is None or passage.verse is None:
        return False
    rows = session.execute(
        public_passages(session)
        .with_only_columns(Passage.verse, Passage.padas)
        .where(
            Passage.edition_id == passage.edition_id,
            Passage.chapter == passage.chapter,
            Passage.verse < passage.verse,
        )
        .order_by(Passage.verse.desc())
    )
    expected = passage.verse
    for verse, padas in rows:
        expected -= 1
        if verse != expected:
            return False
        for pada in reversed(padas):
            if is_speaker_line(pada):
                return same_speaker(line, pada)
    return False


def _continues(a: MatchResult, b: MatchResult) -> bool:
    """Tell if the words of b come immediately after the words of a in one stored text."""
    return (
        a.span is not None
        and b.span is not None
        and a.passage.id == b.passage.id
        and (a.translation and a.translation.id) == (b.translation and b.translation.id)
        and a.span.end == b.span.start
    )


def _is_splice(left: QuotePart, right: QuotePart) -> bool:
    """Tell if the end of the first text and the start of the second text are not there."""
    return all(a.span is not None and not a.span.at_end for a in left.results) and all(
        b.span is not None and not b.span.at_start for b in right.results
    )


def _is_safe_limit(left: QuotePart, right: QuotePart, is_clear: bool) -> bool:
    """Tell if two found parts can be together in a text that is "found".

    Two true lines can make a false verse: a line between them is not there, or the lines are
    from two verses. Thus the division alone is not sufficient, also with a clear limit.
    """
    is_splice = _is_splice(left, right)
    for a in left.results:
        for b in right.results:
            if "reference" in (a.match_kind, b.match_kind):
                return True
            if a.span is None or b.span is None:
                continue
            if a.span.at_end and b.span.at_start and not (a.is_part and b.is_part):
                return True
            is_same_verse = a.passage.id == b.passage.id
            if (a.translation is None) != (b.translation is None):
                if is_same_verse or not is_splice:
                    return True
                continue
            # The same words, or the next words, in a different script.
            repeats = is_same_verse and a.span == b.span
            if (repeats or _continues(a, b)) and left.input_script != right.input_script:
                return True
    return is_clear and not is_splice and not _has_same_verse(left, right)


def _is_safe_sequence(texts: list[tuple[QuotePart, bool]]) -> bool:
    """Examine each found part with the part before it, and with some earlier parts.

    The lines of a verse and of a translation can alternate, and a verse can be between two lines
    of a different verse. The other text must not hide a line that is not there. Thus examine
    also the last part of the same kind, and the last part from the same verse.
    """
    partial = [part for part, _ in texts if all(result.is_part for result in part.results)]
    if any(not _has_same_verse(left, right) for left, right in combinations(partial, 2)):
        # Two halves of two verses can look like one verse. The text between them does not
        # change this (Ruling R51 and m118).
        return False
    for index, (right, is_clear) in enumerate(texts):
        if index and not _is_safe_limit(texts[index - 1][0], right, is_clear):
            return False
        has_kind = False
        for before in range(index - 1, -1, -1):
            left = texts[before][0]
            if _is_translation(left) == _is_translation(right):
                is_same_verse = _has_same_verse(left, right)
                if (
                    before < index - 1
                    and (is_same_verse or not has_kind)
                    and not _is_safe_limit(left, right, is_clear)
                    and not any(_continues(a, b) for a in left.results for b in right.results)
                ):
                    return False
                if is_same_verse:
                    break
                has_kind = True
            is_clear = is_clear or texts[before][1]
    return True


def _has_same_verse(left: QuotePart, right: QuotePart) -> bool:
    passages = {result.passage.id for result in left.results}
    return any(result.passage.id in passages for result in right.results)


def _is_translation(part: QuotePart) -> bool:
    return part.results[0].translation is not None


def _summary(parts: list[QuotePart], limits: list[Part]) -> Verdict:
    if all(part.verdict == "found" for part in parts):
        texts = [(p, limit.is_clear) for p, limit in zip(parts, limits, strict=True) if p.results]
        return "found" if _is_safe_sequence(texts) else "close_match"
    # A speaker line alone does not locate a text.
    if any(part.results for part in parts):
        return "close_match"
    return "not_found"


def _speaker_part(
    session: Session, shown: str, text: str, following: QuotePart | None
) -> QuotePart:
    line = strip_reference(session, text)[0]
    permitted = following is not None and any(
        _permits_speaker(session, line, result.passage)
        for result in following.results
        if result.match_kind != "semantic"
    )
    verdict: Verdict = "found" if permitted else "not_found"
    return QuotePart(shown, verdict, detect_script(line), [], not permitted)


def check_quote(session: Session, text: str, embedder: Embedder) -> QuoteResult:
    """Find a quote in the public passages and translations. Give one of three verdicts.

    First check the full text. If it is not found, check each part of it (Ruling R44).
    """
    editions = _editions_searched(session)
    params = get_params(session)
    _set_trigram_limit(session)
    matcher = _DatabaseMatcher(session, params)
    original, text = text, plain_letters(text)
    full = matcher.check(text)
    headings = [] if full.found else find_headings(text)
    if headings:
        text = hide(text, headings)
        if not any(has_letter(text[:start]) and has_letter(text[end:]) for start, end in headings):
            # A heading at the start or at the end does not divide the text.
            full = matcher.check(text)
    if full.found:
        verdict, results = _finish(session, full, None, params)
        return QuoteResult(verdict, full.script, results, editions)

    opened = open_quote(text)
    limits = divide(opened, find_references(session, opened), matcher, headings)
    checks = [
        None if limit.is_speaker else matcher.check(opened[limit.start : limit.end])
        for limit in limits
    ]
    waiting = [check for check in checks if check is not None and check.needs_vector]
    if not any(check is not None and check.is_located for check in checks):
        # Without a located part, the full text is possibly near one verse.
        waiting += [full] if full.needs_vector else []
    vectors = dict(
        zip(map(id, waiting), _embed([c.text.strip() for c in waiting], embedder), strict=True)
    )

    parts: list[QuotePart] = []
    # A speaker line needs the part after it, so start at the end.
    for limit, check in reversed(list(zip(limits, checks, strict=True))):
        shown = original[limit.start : limit.end].strip()
        if check is None:
            part = _speaker_part(
                session, shown, opened[limit.start : limit.end], parts[0] if parts else None
            )
        else:
            verdict, results = _finish(session, check, vectors.get(id(check)), params)
            compared = _compared_text(check, results)
            part = QuotePart(shown, verdict, check.script, results, check.too_short, compared)
        parts.insert(0, part)
    if parts:
        verdict = _summary(parts, limits)
        if verdict != "not_found":
            return QuoteResult(verdict, full.script, [], editions, parts=parts)

    verdict, results = _finish(session, full, vectors.get(id(full)), params)
    # If no part was long enough for a check, the user must type a longer text.
    is_short = full.too_short and all(part.input_too_short for part in parts)
    if parts and verdict == "not_found" and not is_short:
        return QuoteResult(verdict, full.script, [], editions, parts=parts)
    return QuoteResult(
        verdict,
        full.script,
        results,
        editions,
        full.too_short,
        compared_text=_compared_text(full, results),
    )
