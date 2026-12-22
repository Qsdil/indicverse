import heapq
import logging
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations
from typing import Any, Literal

from pgvector.sqlalchemy import HALFVEC, Vector
from rapidfuzz import fuzz, process
from rapidfuzz.distance import LCSseq
from sqlalchemy import ARRAY, Select, Text, cast, func, literal, select, true
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased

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
from app.modules.search.keyindex import KeyIndex, fewest_equal, public_keys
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

EXACT_LIMIT = 70
# Ruling R30: no step before the character score must remove a text that this score accepts.
# The limit comes from a measurement (Task 14). In a table of 10,092 verses, 100 extracts of one
# pada had the true verse at the rank 37 or better, and none had a rank above 50. In a check of
# 1,226 extracts of the sample verses, no true verse was lost. Task 70 changed the search to the
# letters in sequence. The quote set still locates 30 of 30 with the same limit.
FUZZY_LIMIT = 50
# For a shorter key, almost each text has sufficient equal letters in sequence.
LONG_KEY = 40
SEMANTIC_LIMIT = 5
# The number of near texts that the HNSW index gives. It is more than SEMANTIC_LIMIT, because a
# text in a release that is not valid is not public.
NEAR_LIMIT = 25
# The number of texts that the search in the HNSW index keeps. With the usual value 40, the index
# did not find 6 of 20 near texts. With 100, it did not find 2 (50,000 random vectors).
EF_SEARCH = 100
FOUND_LIMIT = 5
CLOSE_LIMIT = 3
# The number of stored texts that can contain the lines of one paste.
CONTAINING_LIMIT = 200
# A long text has many verses that can have a line in it. The parse removes the wrong ones.
LINE_VERSES_LIMIT = 2000
# The last nasal of a line can be a different letter in the stored key.
NASALS = "mnMNYR"
# The keys of two texts with the same letters have this similarity, or more. Only the last nasal
# can be different.
MIN_SAME_RATIO = 75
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
    # True if the text needed the meaning search, but the embedder gave no answer (Ruling R58).
    semantic_skipped: bool = False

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


def scores(key: str, keys: Sequence[str], lowest: float) -> list[tuple[int, float]]:
    """Give the number and the similarity of each stored key that has the lowest one, or more.

    The similarity is that of parts.similarity.
    """
    numbers: Sequence[int] = range(len(keys))
    if len(key) > LONG_KEY:
        # partial_ratio is slow. The number of equal letters in sequence removes most keys first.
        fewest = fewest_equal(len(key), lowest)
        same = process.extract(key, keys, scorer=LCSseq.similarity, score_cutoff=fewest, limit=None)
        numbers = [number for _, _, number in same]
    out = []
    for is_longer, scorer in ((True, fuzz.partial_ratio), (False, fuzz.ratio)):
        group = [n for n in numbers if (len(key) <= len(keys[n])) == is_longer]
        found = process.extract(
            key, [keys[n] for n in group], scorer=scorer, score_cutoff=lowest, limit=None
        )
        out += [(group[index], score) for _, score, index in found]
    return out


class _Keys:
    """Find the public texts by their keys. Use one object for one quote check.

    The index in memory selects the texts. The index can be old, so each function reads the texts
    again with a query that gives only public rows.
    """

    def __init__(self, session: Session) -> None:
        self.session = session
        self.indexes: dict[str, KeyIndex] = {}

    def index(self, column: InstrumentedAttribute[str]) -> KeyIndex:
        name = str(column)
        if name not in self.indexes:
            self.indexes[name] = public_keys(self.session, column)
        return self.indexes[name]

    def read[Row](
        self, base: Select[Row], column: InstrumentedAttribute[str], ids: list[uuid.UUID]
    ) -> list[Row]:
        """Read the public texts with these ids, in the same sequence."""
        if not ids:
            return []
        rows: Sequence[Any] = (
            self.session.execute(base.where(column.class_.id.in_(ids))).scalars().all()
        )
        return sorted(rows, key=lambda row: ids.index(row.id))

    def containing[Row](
        self,
        base: Select[Row],
        column: InstrumentedAttribute[str],
        keys: Iterable[str],
        limit: int,
    ) -> list[Row]:
        """Give the texts that contain one of the keys. The shortest text is the first one."""
        index = self.index(column)
        found = list({row.id: row for key in keys for row in index.containing(key)}.values())
        found.sort(key=lambda row: (len(row.key), row.place))
        return self.read(base, column, [row.id for row in found[:limit]])

    def near[Row](
        self,
        base: Select[Row],
        column: InstrumentedAttribute[str],
        key: str,
        lowest: float,
    ) -> list[Row]:
        """Give the texts with the highest similarity, if it is not less than the limit."""
        index = self.index(column)
        rows = index.near(key, lowest)
        scored = [
            (-score, rows[number].place, rows[number].id)
            for number, score in scores(key, [row.key for row in rows], lowest)
        ]
        return self.read(
            base, column, [row_id for _, _, row_id in heapq.nsmallest(FUZZY_LIMIT, scored)]
        )

    def verses_in(self, letters: str) -> list[Passage]:
        """Give the verses that possibly have a full line in the letters of a text."""
        index = self.index(Passage.key_slp1)
        found = sorted(index.with_line(letters), key=lambda row: row.place)
        ids = [row.id for row in found[:LINE_VERSES_LIMIT]]
        return self.read(public_passages(self.session), Passage.key_slp1, ids)


def _passages_of(session: Session, translations: Iterable[Translation]) -> dict[uuid.UUID, Passage]:
    """Give the public passage of each translation, by its item id."""
    ids = {translation.passage_item_id for translation in translations}
    if not ids:
        return {}
    rows = session.execute(public_passages(session).where(Passage.item_id.in_(ids))).scalars()
    return {passage.item_id: passage for passage in rows}


def _stored_verse(passage: Passage) -> StoredText:
    return StoredText(passage.item_id, passage.key_slp1, padas=tuple(passage.padas), row=passage)


def _without_last_nasal(key: str) -> str:
    """Remove a nasal at the end. It can be a different letter in the stored key."""
    return key[:-1] if key[-1:] in NASALS else key


def _char_candidates(keys: _Keys, user: UserText, params: QuoteParams) -> list[_Candidate]:
    session, key = keys.session, user.key
    base = public_passages(session)
    long_enough = len(key) >= params.min_found_key_len
    # A text with the same letters always has the second similarity or more.
    lowest = min(params.found_ratio, params.close_ratio, MIN_SAME_RATIO)

    def candidate(passage: Passage) -> _Candidate | None:
        span = _stored_verse(passage).span(user)
        same = span is not None
        score = _score(key, passage.key_slp1, same)
        found = long_enough and score >= params.found_ratio
        close = len(key) >= params.min_close_key_len and score >= params.close_ratio
        if not (found or close):
            return None
        result = MatchResult(
            passage=passage,
            translation=None,
            score=score,
            match_kind="exact" if same else "chars",
            comparison=compare_rows(user.text, passage.padas),
            span=span,
        )
        return _Candidate(result, found, close)

    exact = keys.containing(base, Passage.key_slp1, [_without_last_nasal(key)], EXACT_LIMIT)
    out = [one for passage in exact if (one := candidate(passage)) is not None]
    if any(one.found for one in out):
        # A result of the fuzzy search is not better than an exact one.
        return out
    seen = {passage.id for passage in exact}
    for passage in keys.near(base, Passage.key_slp1, key, lowest):
        if passage.id not in seen and (one := candidate(passage)) is not None:
            out.append(one)
    return out


def _translation_candidates(
    keys: _Keys, user: UserText, params: QuoteParams, only_exact: bool
) -> list[_Candidate]:
    """Find the translations that are near the text. With only_exact, find only the same words."""
    key = user.word_key
    if not key:
        return []
    session = keys.session
    base = public_translations(session)

    def candidates(rows: list[Translation]) -> list[_Candidate]:
        out = []
        passages = _passages_of(session, rows)
        for row in rows:
            span = word_span(user.text, row.text)
            score = _score(key, row.key_norm, span is not None)
            found = (
                score >= params.translation_found_ratio and len(key) >= params.translation_min_len
            )
            close = score >= params.close_ratio
            passage = passages.get(row.passage_item_id)
            if passage is None or not (found or close):
                continue
            result = MatchResult(passage, row, score, "translation", [], span)
            out.append(_Candidate(result, found, close))
        return out

    exact = keys.containing(base, Translation.key_norm, [key], EXACT_LIMIT)
    out = candidates(exact)
    if only_exact or any(one.found for one in out):
        return out
    seen = {row.id for row in exact}
    lowest = min(params.translation_found_ratio, params.close_ratio)
    fuzzy = keys.near(base, Translation.key_norm, key, lowest)
    return out + candidates([row for row in fuzzy if row.id not in seen])


def _embed(texts: list[str], embedder: Embedder) -> list[list[float]] | None:
    """Get the vectors of all the texts in one batch. An error gives None."""
    if not texts:
        return []
    try:
        vectors = embedder.embed(texts)
    except Exception as error:
        log.warning("Semantic step skipped: the embedder failed: %s", error)
        return None
    if len(vectors) != len(texts) or any(len(vector) != DIMENSIONS for vector in vectors):
        log.warning("Semantic step skipped: the embedder gave a wrong vector.")
        return None
    return vectors


@dataclass(frozen=True)
class NearText:
    """A public text and its similarity to a vector, from -1 to 1."""

    passage: Passage
    translation: Translation | None
    similarity: float


def _nearest_ids(
    keys: _Keys,
    column: InstrumentedAttribute[str],
    base: Select[Any],
    vectors: list[list[float]],
    lowest: float,
) -> list[list[tuple[float, uuid.UUID]]]:
    """Give the similarity and the id of the nearest public texts of each vector.

    A small table gets a full search. In a large table, the HNSW index gives some near texts. The
    index uses numbers with less precision. The full vectors of these texts then give the order.
    """
    session, model = keys.session, column.class_
    texts = func.unnest(cast([str(vector) for vector in vectors], ARRAY(Text)))
    text = texts.table_valued("vector", with_ordinality="number").render_derived()
    full, half = Vector(DIMENSIONS), HALFVEC(DIMENSIONS)
    # Postgres reads the numbers of each text one time, and not one time for each comparison.
    wanted = (
        select(
            text.c.number,
            cast(text.c.vector, full).label("full"),
            cast(text.c.vector, half).label("half"),
        )
        .cte("wanted")
        .prefix_with("MATERIALIZED")
    )
    similarity = 1 - model.embedding.cosine_distance(wanted.c.full)
    query = (
        base.with_only_columns(wanted.c.number, similarity, model.id)
        .join(wanted, true())
        .where(model.embedding.is_not(None), similarity >= lowest)
    )
    if keys.index(column).is_large:
        session.execute(select(func.set_config("hnsw.ef_search", str(EF_SEARCH), True)))
        stored = aliased(model)
        near = (
            select(stored.id)
            # The index has only the released texts. A parameter here can hide this from Postgres.
            .where(stored.status == literal("released", literal_execute=True))
            .where(stored.embedding.is_not(None))
            .order_by(
                cast(stored.embedding, half).cosine_distance(wanted.c.half),
            )
            .limit(NEAR_LIMIT)
            .lateral("near")
        )
        query = query.join(near, near.c.id == model.id)
    found: list[list[tuple[float, uuid.UUID]]] = [[] for _ in vectors]
    for number, nearness, row_id in session.execute(query):
        found[number - 1].append((nearness, row_id))
    return [sorted(one, key=lambda row: (-row[0], row[1]))[:SEMANTIC_LIMIT] for one in found]


def nearest_texts(
    session: Session,
    vectors: list[list[float]],
    lowest: float = -1.0,
    keys: _Keys | None = None,
) -> list[list[NearText]]:
    """Find the public passages and translations that are the nearest to each vector."""
    if not vectors:
        return []
    keys = keys or _Keys(session)
    verses = _nearest_ids(keys, Passage.key_slp1, public_passages(session), vectors, lowest)
    others = _nearest_ids(keys, Translation.key_norm, public_translations(session), vectors, lowest)
    passages = {
        row.id: row
        for row in keys.read(
            public_passages(session), Passage.key_slp1, [i for one in verses for _, i in one]
        )
    }
    translations = {
        row.id: row
        for row in keys.read(
            public_translations(session),
            Translation.key_norm,
            [i for one in others for _, i in one],
        )
    }
    of_item = _passages_of(session, translations.values())
    return [
        [
            *(NearText(passages[i], None, nearness) for nearness, i in near if i in passages),
            *(
                NearText(of_item[row.passage_item_id], row, nearness)
                for nearness, i in others[number]
                if (row := translations.get(i)) and row.passage_item_id in of_item
            ),
        ]
        for number, near in enumerate(verses)
    ]


def _semantic_candidates(near: Iterable[NearText], params: QuoteParams) -> list[_Candidate]:
    """Use the texts near the input meaning. A semantic hit can only give close_match."""
    return [
        # Use the same 0-100 scale as the character scores.
        _Candidate(
            MatchResult(one.passage, one.translation, one.similarity * 100, "semantic", []),
            found=False,
            close=True,
        )
        for one in near
        # A value that is not a number is not more than the limit.
        if one.similarity >= params.semantic_min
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


def _check_text(keys: _Keys, text: str, params: QuoteParams) -> _Check:
    """Check one text with the strict rules."""
    session = keys.session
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
    check.candidates = _char_candidates(keys, user, params)
    check.candidates += _translation_candidates(keys, user, params, only_exact=bool(check.found))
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

    # A result of the letters comes before a result of the meaning. The two scores have no
    # common scale, and only the first one has a comparison (m166).
    # Some verses have the same words. The verse that the user typed is the first one.
    ordered = sorted(
        best.values(),
        key=lambda r: (
            r.match_kind == "semantic",
            -r.score,
            len(wrong(r)) if typed else 0,
            r.passage.ref,
        ),
    )
    if not ordered or not wrong(ordered[0]):
        return ordered[:limit]
    return [
        replace(result, typed_ref=bad[0].label) if (bad := wrong(result)) else result
        for result in ordered[:limit]
    ]


def _finish(
    session: Session, check: _Check, near: list[NearText], params: QuoteParams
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
        for c in _semantic_candidates(near, params)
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
        self.keys = _Keys(session)
        self.params = params
        self.close_ratio = params.close_ratio
        self.checks: dict[str, _Check] = {}

    def check(self, text: str) -> _Check:
        if text not in self.checks:
            self.checks[text] = _check_text(self.keys, text, self.params)
        return self.checks[text]

    def containing(self, texts: list[UserText]) -> list[StoredText]:
        session, size = self.session, self.params.min_close_key_len
        keys = {key for text in texts if len(key := _without_last_nasal(text.key)) >= size}
        verses = self.keys.containing(
            public_passages(session), Passage.key_slp1, keys, CONTAINING_LIMIT
        )
        out = [_stored_verse(passage) for passage in verses]
        keys = {text.word_key for text in texts if len(text.word_key) >= size}
        found = self.keys.containing(
            public_translations(session), Translation.key_norm, keys, CONTAINING_LIMIT
        )
        passages = _passages_of(session, found)
        for row in found:
            passage = passages.get(row.passage_item_id)
            if passage is not None:
                out.append(
                    StoredText(passage.item_id, row.key_norm, translation=row.text, row=passage)
                )
        return out

    def verses_in(self, text: UserText) -> list[StoredText]:
        return [_stored_verse(verse) for verse in self.keys.verses_in(text.readings[0].base)]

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
    # The usual value 4 is for a hard disk. With it, Postgres can read all the rows and not
    # an index. The setting ends with the transaction.
    session.execute(select(func.set_config("random_page_cost", "1.1", True)))
    editions = _editions_searched(session)
    params = get_params(session)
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
        verdict, results = _finish(session, full, [], params)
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
    embedded = _embed([check.text.strip() for check in waiting], embedder)
    skipped = embedded is None
    found = nearest_texts(session, embedded or [], params.semantic_min, matcher.keys)
    near = dict(zip(map(id, waiting), found, strict=not skipped))

    parts: list[QuotePart] = []
    # A speaker line needs the part after it, so start at the end.
    for limit, check in reversed(list(zip(limits, checks, strict=True))):
        shown = original[limit.start : limit.end].strip()
        if check is None:
            part = _speaker_part(
                session, shown, opened[limit.start : limit.end], parts[0] if parts else None
            )
        else:
            verdict, results = _finish(session, check, near.get(id(check), []), params)
            compared = _compared_text(check, results)
            part = QuotePart(shown, verdict, check.script, results, check.too_short, compared)
        parts.insert(0, part)
    if parts:
        verdict = _summary(parts, limits)
        if verdict != "not_found":
            return QuoteResult(
                verdict, full.script, [], editions, parts=parts, semantic_skipped=skipped
            )

    verdict, results = _finish(session, full, near.get(id(full), []), params)
    # If no part was long enough for a check, the user must type a longer text.
    is_short = full.too_short and all(part.input_too_short for part in parts)
    if parts and verdict == "not_found" and not is_short:
        return QuoteResult(
            verdict, full.script, [], editions, parts=parts, semantic_skipped=skipped
        )
    return QuoteResult(
        verdict,
        full.script,
        results,
        editions,
        full.too_short,
        compared_text=_compared_text(full, results),
        semantic_skipped=skipped,
    )
