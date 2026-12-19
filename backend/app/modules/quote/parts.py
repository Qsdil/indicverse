"""Divide a paste into parts, for example two verses (Rulings R40 and R44).

This module only finds the limits. It gives no verdict. The quote service checks each part with
the strict rules. The parts are consecutive slices, so no character of the paste goes away.
"""

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from typing import Literal, Protocol

from rapidfuzz import fuzz

from app.modules.search.letters import (
    QUOTE_PAIR,
    Letters,
    Span,
    find_part,
    is_letter,
    parse_letters,
    part_span,
    user_readings,
    word_span,
)
from app.modules.search.normalize import text_key, to_key
from app.modules.search.reference import TypedRef

MAX_PARTS = 12
# Twelve verses on four lines, with some references and speaker lines.
MAX_PIECES = 60
# A shorter piece cannot have two lines of a verse. A line has 16 syllables or more.
MIN_VERSE_KEY_LEN = 40
MIN_LINE_LETTERS = 12
# A changed line has this similarity, or more, to the verse that it belongs to.
LINE_RATIO = 60

# The limit before a piece. Only a clear limit shows that the user starts a different text.
SAME_LINE, NEW_LINE, CLEAR = 0, 1, 2

_VERSE_END = r"(?:॥|[।|]{2,})"
_VERSE_LIMIT = re.compile(rf"{_VERSE_END}(?:[\s\d.:,–-]*{_VERSE_END})?")
_DANDA = re.compile(r"[।|]")
_LATIN_COLON = re.compile(r"(?<=[^\W\d_\u0900-\u097f]):(?=\s)")
_LINE_BREAK = re.compile(r"\r\n|[\n\r\x0b\x0c\x85\u2028\u2029]")

_SPEECH = re.compile(
    "(?:[उु]वाच|uv(?:\u0101|a\u0304?)ca|said|says|कहा)(?![\\w\u0900-\u0963])[\\s:,;।|–—-]*",
    re.IGNORECASE,
)
_UVACA = re.compile("uvAca$")
MAX_SPEAKER_LETTERS = 30
# The persons who speak in the Gita. The edition decides who speaks each verse.
_SANSKRIT_LINES = {
    "krishna": ("श्रीभगवानुवाच", "भगवानुवाच", "श्रीकृष्ण उवाच", "कृष्ण उवाच"),
    "arjuna": ("अर्जुन उवाच",),
    "sanjaya": ("सञ्जय उवाच",),
    "dhritarashtra": ("धृतराष्ट्र उवाच",),
}
_LATIN_NAMES = {
    "krishna": "krishna|krsna|bhagavan|sribhagavan|(?:blessed|supreme) lord",
    "arjuna": "arjuna|arjun",
    "sanjaya": "sanjaya|sanjay",
    "dhritarashtra": "dhritarashtra|dhrtarastra",
}
_HINDI_NAMES = {
    "krishna": "(?:श्री ?)?कृष्ण|(?:श्री ?)?भगवान",
    "arjuna": "अर्जुन",
    "sanjaya": "संजय|सञ्जय",
    "dhritarashtra": "धृतराष्ट्र",
}
_SPEAKERS = {
    person: re.compile(
        rf"(?:(?:the|lord|king|sri|shri|bhagavan) )*(?:{_LATIN_NAMES[person]}) (?:said|says|uvaca)"
        rf"|(?:भगवान )?(?:{_HINDI_NAMES[person]}) ने कहा"
    )
    for person in _LATIN_NAMES
}

# A closing mark, a space, and an opening mark: there is more than one quotation.
_MORE_QUOTES = re.compile(r"['’][^\w'‘’]*\s[^\w'‘’]*['‘]")

Kind = Literal["text", "reference", "speaker"]


@dataclass(frozen=True)
class Piece:
    """The smallest slice that a limit gives. Some pieces together make a part."""

    start: int
    end: int
    limit: int
    kind: Kind
    script: str | None


@dataclass(frozen=True)
class Part:
    start: int
    end: int
    is_speaker: bool
    # True if a clear limit, a reference, or a speaker line is before this part.
    is_clear: bool


class UserText:
    """The forms of a user text that the comparisons use."""

    def __init__(self, text: str) -> None:
        self.text = text

    @cached_property
    def readings(self) -> list[Letters]:
        return user_readings(self.text)

    @cached_property
    def key(self) -> str:
        return to_key(self.text)

    @cached_property
    def word_key(self) -> str:
        return text_key(self.text)


@dataclass(frozen=True, eq=False)
class StoredText:
    """A public text: the padas of a verse, or the text of its translation."""

    passage_id: object
    key: str
    padas: tuple[str, ...] = ()
    translation: str | None = None
    row: object = field(default=None, repr=False)

    def span(self, user: UserText) -> Span | None:
        if self.translation is not None:
            return word_span(user.text, self.translation)
        return verse_span(user, self.padas)

    def _key(self, user: UserText) -> str:
        return user.key if self.translation is None else user.word_key

    def ratio(self, user: UserText) -> float:
        return similarity(self._key(user), self.key)

    def has_line(self, user: UserText) -> bool:
        key = self._key(user)
        return len(key) <= len(self.key) and fuzz.partial_ratio(key, self.key) >= LINE_RATIO

    def is_like_speaker(self, user: UserText) -> bool:
        """Tell if the text is the speaker line of this verse with a wrong letter."""
        return _has_speaker(self.padas) and fuzz.ratio(user.key, to_key(self.padas[0])) >= 75


class Matcher(Protocol):
    """The questions that the division asks the quote service."""

    close_ratio: float

    def containing(self, texts: list[UserText]) -> list[StoredText]:
        """Give the public texts that possibly contain one of the texts."""

    def similar_verses(self, text: UserText) -> list[StoredText]: ...

    def is_long(self, stored: StoredText, text: UserText) -> bool:
        """Tell if the text is long enough for the verdict "found"."""

    def best_verse(self, text: str) -> StoredText | None:
        """Check the text. Give the verse of the best result, or None."""

    def agrees(self, stored: StoredText, typed: TypedRef) -> bool: ...


def similarity(needle: str, stored: str) -> float:
    if len(needle) <= len(stored):
        return fuzz.partial_ratio(needle, stored)
    return fuzz.ratio(needle, stored)


# Stored texts repeat for each part. Do not parse them again.
_stored_letters = lru_cache(maxsize=1024)(parse_letters)


def verse_span(user: UserText, padas: Sequence[str]) -> Span | None:
    """Find the user text in a verse. The speaker line is not a part of the verse itself."""
    body = len(_stored_letters(padas[0]).base) if _has_speaker(padas) else 0
    return part_span(user.readings, _stored_letters(" ".join(padas)), body)


def _has_speaker(padas: Sequence[str]) -> bool:
    return len(padas) > 1 and is_speaker_line(padas[0])


# Speaker lines


def _same_letters(first: str, second: str) -> bool:
    stored = _stored_letters(second)
    return any(
        len(reading.base) == len(stored.base) and find_part(reading, stored) == 0
        for reading in user_readings(first)
    )


@lru_cache(maxsize=1024)
def _person(text: str) -> str | None:
    key = text_key(text)
    for person, pattern in _SPEAKERS.items():
        if pattern.fullmatch(key):
            return person
    for person, forms in _SANSKRIT_LINES.items():
        if any(_same_letters(text, form) for form in forms):
            return person
    return None


def is_speaker_line(text: str) -> bool:
    """Tell if a text has only a speaker and "said", for example "अर्जुन उवाच"."""
    if len(text) > 100 or not _SPEECH.search(text):
        return False
    if _person(text) is not None:
        return True
    base = parse_letters(text).base
    return len(base) <= MAX_SPEAKER_LETTERS and _UVACA.search(base) is not None


def same_speaker(line: str, stored_line: str) -> bool:
    person = _person(line)
    if person is not None and person == _person(stored_line):
        return True
    return _same_letters(line, stored_line)


# Limits


def open_quote(text: str) -> str:
    """Replace one pair of single quotation marks around the full paste. Keep the length.

    Without this, the first part and the last part each have one mark, and one mark alone is an
    avagraha. If there are more pairs, each part has its own pair.
    """
    if _MORE_QUOTES.search(text):
        return text
    return QUOTE_PAIR.sub(r'\1"\2"\3', text)


def _script(word: str) -> str | None:
    """Give the Unicode script of a word. Devanagari wins, as in detect_script."""
    names = [unicodedata.name(char, "?").split()[0] for char in word if is_letter(char)]
    names = [name for name in names if name not in ("MODIFIER", "COMBINING")]
    if "DEVANAGARI" in names:
        return "DEVANAGARI"
    return names[0] if names else None


def _cuts(text: str, references: Sequence[tuple[int, int]], more: Sequence[int]) -> dict[int, int]:
    cuts = {0: SAME_LINE}

    def add(position: int, limit: int) -> None:
        if position < len(text) and not any(s < position < e for s, e in references):
            cuts[position] = max(limit, cuts.get(position, limit))

    for space in re.finditer(r"\s+", text):
        breaks = len(_LINE_BREAK.findall(space[0]))
        if breaks:
            add(space.end(), min(breaks, CLEAR))
    for match in _VERSE_LIMIT.finditer(text):
        add(match.end(), CLEAR)
    for pattern in (_DANDA, _LATIN_COLON):
        for match in pattern.finditer(text):
            add(match.end(), SAME_LINE)
    for position in more:
        add(position, SAME_LINE)
    for start, end in references:
        add(start, SAME_LINE)
        add(end, SAME_LINE)
    script = None
    for word in re.finditer(r"\S+", text):
        found = _script(word[0])
        if script and found and found != script:
            add(word.start(), SAME_LINE)
        script = found or script
    for match in _SPEECH.finditer(text):
        ordered = sorted(cuts)
        start = ordered[bisect_right(ordered, match.start()) - 1]
        # In a line, other words can also end with "उवाच": "तमुवाच हृषीकेशः".
        if len(text[start : match.end()]) <= 100 and _person(text[start : match.end()]):
            add(match.end(), SAME_LINE)
    return cuts


def split(
    text: str, references: Sequence[tuple[int, int]] = (), more: Sequence[int] = ()
) -> list[Piece]:
    """Cut the text at each possible limit. The pieces together are the full text.

    A slice with no letters, for example "॥ ४७ ॥", goes to the piece before it.
    """
    cuts = _cuts(text, references, more)
    starts = sorted(cuts)
    reference_starts = {start for start, _ in references}
    pieces: list[Piece] = []
    first, limit = 0, SAME_LINE
    for start, end in zip(starts, [*starts[1:], len(text)], strict=True):
        limit = max(limit, cuts[start])
        one = text[start:end]
        if not any(map(is_letter, one)):
            if pieces:
                last = pieces[-1]
                pieces[-1] = Piece(last.start, end, last.limit, last.kind, last.script)
                first = end
            continue
        if start in reference_starts:
            kind: Kind = "reference"
        else:
            kind = "speaker" if is_speaker_line(one) else "text"
        pieces.append(Piece(first, end, limit, kind, _script(one)))
        first, limit = end, SAME_LINE
    return pieces


# Groups


@dataclass(frozen=True)
class _Group:
    """Some adjacent pieces. spans has the stored texts that they belong to."""

    first: int
    last: int
    kind: Kind = "text"
    spans: dict[StoredText, Span] = field(default_factory=dict)


class _Division:
    def __init__(
        self,
        text: str,
        references: Sequence[tuple[int, int, TypedRef]],
        matcher: Matcher,
    ) -> None:
        self.text = text
        self.references = references
        self.matcher = matcher
        self.pieces = split(text, self._places())
        self.stored: list[StoredText] = []

    def _places(self) -> list[tuple[int, int]]:
        return [(start, end) for start, end, _ in self.references]

    def _slice(self, first: int, last: int) -> UserText:
        return UserText(self.text[self.pieces[first].start : self.pieces[last].end])

    def run(self) -> list[Part]:
        if len(self.pieces) > MAX_PIECES:
            return []
        self._load()
        if not 1 < len(self.pieces) <= MAX_PIECES:
            return []
        groups = self._with_speakers(self._runs(self._mend(self._join())))
        return self._parts(groups)

    def _load(self) -> None:
        """Get the stored texts. Cut a long piece at the limits of each verse in it."""
        texts = [
            self._slice(index, index)
            for index, piece in enumerate(self.pieces)
            if piece.kind == "text"
        ]
        starts = [piece.start for piece in self.pieces if piece.kind == "text"]
        self.stored = self.matcher.containing(texts)
        known = {stored.passage_id for stored in self.stored if stored.translation is None}
        more: list[int] = []
        for start, text in zip(starts, texts, strict=True):
            if len(text.key) < MIN_VERSE_KEY_LEN:
                continue
            if any(stored.span(text) for stored in self.stored):
                continue
            for verse in self.matcher.similar_verses(text):
                cuts = _verse_cuts(text, verse)
                more += [start + cut for cut in cuts]
                if cuts and verse.passage_id not in known:
                    known.add(verse.passage_id)
                    self.stored.append(verse)
        if more:
            self.pieces = split(self.text, self._places(), more)

    def _spans(self, text: UserText, stored: Sequence[StoredText]) -> dict[StoredText, Span]:
        found = ((one, one.span(text)) for one in stored)
        return {one: span for one, span in found if span is not None}

    def _join(self) -> list[_Group]:
        """Join adjacent pieces while they are together a part of one stored text."""
        groups = []
        index = 0
        while index < len(self.pieces):
            piece = self.pieces[index]
            if piece.kind == "reference":
                groups.append(_Group(index, index, "reference"))
                index += 1
                continue
            last = index
            text = self._slice(index, last)
            spans = self._spans(text, self.stored)
            while spans and last + 1 < len(self.pieces):
                if self.pieces[last + 1].kind == "reference":
                    break
                longer = self._slice(index, last + 1)
                more = self._spans(longer, list(spans))
                if not more:
                    break
                last, text, spans = last + 1, longer, more
            if last == index and piece.kind == "speaker":
                groups.append(_Group(index, index, "speaker"))
            else:
                # A short text is a part of too many verses.
                spans = {s: span for s, span in spans.items() if self.matcher.is_long(s, text)}
                if spans:
                    groups.append(_Group(index, last, "text", spans))
                else:
                    # A piece can also start a verse that a short line before it does not.
                    groups.append(_Group(index, index))
                    last = index
            index = last + 1
        return groups

    def _mend(self, groups: list[_Group]) -> list[_Group]:
        """Join the lines of one verse if a line has a different word, or is not there.

        The result is one text for the check. It can only be a close match, because _join found
        no stored text that contains it.
        """
        done = False
        while not done:
            done = True
            for size in (3, 2):
                for at in range(len(groups) - size + 1):
                    joined = self._mended(groups[at : at + size])
                    if joined is not None:
                        groups = [*groups[:at], joined, *groups[at + size :]]
                        done = False
                        break
                if not done:
                    break
        return groups

    def _is_known_speaker(self, group: _Group) -> bool:
        return (
            group.kind == "speaker"
            and _person(self._slice(group.first, group.last).text) is not None
        )

    def _mended(self, window: list[_Group]) -> _Group | None:
        left, right = window[0], window[-1]
        if any(group.kind == "reference" or self._is_known_speaker(group) for group in window):
            return None
        if len({self.pieces[g.first].script for g in (left, right)}) > 1:
            return None
        if len(window) == 3 and window[1].spans:
            return None
        text = self._slice(left.first, right.last)
        for stored in left.spans or right.spans:
            a, b = left.spans.get(stored), right.spans.get(stored)
            if a and b:
                possible = a.end <= b.start
                span = Span(a.start, b.end, a.at_start, b.at_end)
            elif len(window) == 3 or self.pieces[right.first].limit == CLEAR:
                possible = False
            elif a:
                possible = (
                    not right.spans
                    and not a.at_end
                    and stored.has_line(self._slice(right.first, right.last))
                )
                span = Span(a.start, a.end, a.at_start, False)
            else:
                assert b is not None  # The stored text is in left.spans or in right.spans.
                line = self._slice(left.first, left.last)
                # At the start of the verse, only its speaker line can come before it.
                is_line = stored.is_like_speaker if b.at_start else stored.has_line
                possible = not left.spans and b.start > 0 and is_line(line)
                span = Span(b.start, b.end, False, b.at_end)
            if possible and stored.ratio(text) >= self.matcher.close_ratio:
                return _Group(left.first, right.last, "text", {stored: span})
        return None

    def _runs(self, groups: list[_Group]) -> list[_Group]:
        """Join the adjacent pieces that no stored text contains."""
        out: list[_Group] = []
        run: list[_Group] = []
        for group in groups:
            is_free = group.kind == "text" and not group.spans
            if run:
                piece = self.pieces[group.first]
                same = piece.script == self.pieces[run[-1].first].script
                if not (is_free and same and piece.limit != CLEAR):
                    out += self._divide_run(run)
                    run = []
            if is_free:
                run.append(group)
            else:
                out.append(group)
        return out + self._divide_run(run)

    def _best(self, first: int, last: int) -> object | None:
        verse = self.matcher.best_verse(self._slice(first, last).text)
        return verse.passage_id if verse else None

    def _with_speakers(self, groups: list[_Group]) -> list[_Group]:
        """Join a speaker line to a changed verse, if the verse has this speaker line."""
        out: list[_Group] = []
        for group in groups:
            if out and out[-1].kind == "speaker" and self._is_speaker_of(out[-1], group):
                group = _Group(out.pop().first, group.last)
            out.append(group)
        return out

    def _is_speaker_of(self, speaker: _Group, group: _Group) -> bool:
        if group.kind != "text":
            return False
        if self.pieces[speaker.first].script != self.pieces[group.first].script:
            return False
        text = self._slice(group.first, group.last)
        if any(stored.span(text) for stored in group.spans):
            return False  # A true part stays alone.
        verse = self.matcher.best_verse(text.text)
        return (
            verse is not None
            and _has_speaker(verse.padas)
            and same_speaker(self._slice(speaker.first, speaker.last).text, verse.padas[0])
            and self._best(speaker.first, group.last) == verse.passage_id
        )

    def _divide_run(self, run: list[_Group]) -> list[_Group]:
        """Keep a run as one text if a verse is near it. Else look at each piece."""
        if len(run) < 2 or self._best(run[0].first, run[-1].last) is not None:
            return [_Group(run[0].first, run[-1].last)] if run else []
        out: list[tuple[_Group, object | None]] = []
        for group in run:
            best = self._best(group.first, group.last)
            if out and out[-1][1] == best:
                joined = _Group(out[-1][0].first, group.last)
                if best is None or self._best(joined.first, joined.last) == best:
                    out[-1] = (joined, best)
                    continue
            out.append((group, best))
        return [group for group, _ in out]

    def _breaks(self, left: int, right: int) -> int:
        """Count the line breaks between two pieces, from the last to the first letter."""
        a, b = self.pieces[left], self.pieces[right]
        end = a.end
        while end > a.start and not self.text[end - 1].isalnum():
            end -= 1
        start = b.start
        while start < b.end and not self.text[start].isalnum():
            start += 1
        return min(len(_LINE_BREAK.findall(self.text[end:start])), CLEAR)

    def _agrees(self, group: _Group, first: int, last: int) -> bool:
        """Tell if a reference in these pieces is the reference of the text."""
        start, end = self.pieces[first].start, self.pieces[last].end
        typed = [typed for s, _, typed in self.references if start <= s < end]
        return any(self.matcher.agrees(stored, one) for stored in group.spans for one in typed)

    def _parts(self, groups: list[_Group]) -> list[Part]:
        """Put each reference with the text that it belongs to. Give the parts."""
        texts = [index for index, group in enumerate(groups) if group.kind != "reference"]
        if not texts:
            return [self._part(g.first, g.last, g, True) for g in groups]
        first_is_reference = texts[0] > 0
        # For each text group, the first and the last piece with its references.
        limits = {index: [groups[index].first, groups[index].last] for index in texts}
        for left, right in zip([None, *texts], [*texts, None], strict=True):
            begin = 0 if left is None else left + 1
            end = len(groups) if right is None else right
            if begin == end:
                continue
            first, last = groups[begin].first, groups[end - 1].last
            if left is None:
                assert right is not None  # There is one text or more.
                limits[right][0] = first
            elif right is None:
                limits[left][1] = last
            elif (
                end - begin > 1
                and self._agrees(groups[left], first, first)
                and self._agrees(groups[right], last, last)
                and not self._agrees(groups[left], last, last)
            ):
                # One reference after the text, and one before the next text.
                limits[left][1], limits[right][0] = last - 1, last
            elif self._belongs_to_next(groups, left, right, first, last, first_is_reference):
                limits[right][0] = first
            else:
                limits[left][1] = last
        parts = []
        for index in texts:
            group = groups[index]
            before = texts[texts.index(index) - 1] if index != texts[0] else None
            is_clear = before is not None and (
                before + 1 != index
                or groups[before].kind == "speaker"
                or self.pieces[group.first].limit == CLEAR
            )
            first, last = limits[index]
            parts.append(self._part(first, last, group, is_clear))
        return parts

    def _belongs_to_next(
        self,
        groups: list[_Group],
        left: int,
        right: int,
        first: int,
        last: int,
        first_is_reference: bool,
    ) -> bool:
        # "— BG 2.47" comes after its text, and "BG 2.47:" comes before its text.
        starts = [s for s, _, _ in self.references if s < self.pieces[first].end]
        has_dash = self.text[: starts[-1]].rstrip()[-1:] in tuple("-–—")
        if groups[left].kind != "speaker" and has_dash:
            return False
        if self.text[: self.pieces[last].end].rstrip().endswith(":"):
            return True

        def rank(index: int, breaks: int, is_usual: bool) -> tuple[bool, int, bool, bool, bool]:
            """The text with the lowest rank gets the reference."""
            group = groups[index]
            agrees = self._agrees(group, first, last)
            return (group.kind == "speaker", breaks, not agrees, not group.spans, not is_usual)

        before = rank(left, self._breaks(groups[left].last, first), not first_is_reference)
        after = rank(right, self._breaks(last, groups[right].first), first_is_reference)
        return after < before

    def _part(self, first: int, last: int, group: _Group, is_clear: bool) -> Part:
        return Part(
            self.pieces[first].start, self.pieces[last].end, group.kind == "speaker", is_clear
        )


def _verse_cuts(text: UserText, verse: StoredText) -> list[int]:
    """Give the positions where a full verse, or a full line of it, is in a longer text."""
    letters = text.readings[0]
    padas = verse.padas[1:] if _has_speaker(verse.padas) else verse.padas
    words = list(re.finditer(r"\S+", text.text))
    cuts = []
    for line in dict.fromkeys([" ".join(padas), *padas]):
        stored = _stored_letters(line)
        start = find_part(stored, letters) if len(stored.base) >= MIN_LINE_LETTERS else None
        if start is not None:
            last = letters.word_of[start + len(stored.base) - 1]
            cuts += [words[letters.word_of[start]].start(), words[last].end()]
    return cuts


def divide(
    text: str, references: Sequence[tuple[int, int, TypedRef]], matcher: Matcher
) -> list[Part]:
    """Give the parts of a paste. The list is empty if the paste is one text."""
    parts = _Division(text, references, matcher).run()
    return parts if 1 < len(parts) <= MAX_PARTS else []
