import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.register.models import Source
from app.modules.search.normalize import text_key

MAX_NUMBER = 999

# <alias> [chapter] <n> <separator> <m>. The \d class also matches Devanagari digits.
_PATTERN = re.compile(
    r"^(?P<alias>.+?)\s*(?:chapter|अध्याय)?\s*(?P<chapter>\d+)"
    r"(?:\s|[.:,/-]|verse|श्लोक)+(?P<verse>\d+)$",
    re.IGNORECASE,
)

MAX_ALIAS_WORDS = 6
_HONORIFIC = re.compile("^(?:श्रीमद्|srimad|shrimad)")
_WORD = re.compile(r"[^\s\d()\[\]{}.,:;/|।॥\"“”«»–—-]+")
_OPENING_MARKS = " \t\n([{–—-"
# [chapter] <n> <separator> <m>, or a range of verses.
_NUMBERS = (
    r"[\s.,:]*(?:(?:chapter|अध्याय)\s*)?\d+(?:\s|[.:,/-]|verse|श्लोक)+\d+(?:\s*[–-]\s*\d+)?(?!\d)"
)
_NUMBERS_ONLY = re.compile(_NUMBERS, re.IGNORECASE)
_NUMBERS_AT_END = re.compile(_NUMBERS + r"(?P<marks>[\s)\]}.,।॥|\"”*_~'’]*)$", re.IGNORECASE)
_NUMBERS_AT_START = re.compile(_NUMBERS + r"[\s)\]}.,:–—*_~-]*", re.IGNORECASE)
_SINGLE_MARK = re.compile("['‘’]")
_AFTER_QUOTED = re.compile(r"['’][\s)\]}.,:–—*_~-]*")
_AFTER_REFERENCE = re.compile(r"[)\]}.,:\"”*_~]*")
_BEFORE_REFERENCE = '([{"“*_~'


@dataclass(frozen=True)
class ParsedRef:
    source_code: str
    chapter: int
    verse: int


@dataclass(frozen=True)
class TypedRef:
    """A reference that the user typed. It can be a range of verses."""

    source_code: str
    first: tuple[int, int]
    last: tuple[int, int]

    @property
    def label(self) -> str:
        label = f"{self.source_code} {self.first[0]}.{self.first[1]}"
        if self.last == self.first:
            return label
        if self.last[0] == self.first[0]:
            return f"{label}-{self.last[1]}"
        return f"{label}-{self.last[0]}.{self.last[1]}"

    def includes(self, source_code: str, chapter: int | None, verse: int | None) -> bool:
        if source_code != self.source_code or chapter is None or verse is None:
            return False
        return self.first <= (chapter, verse) <= self.last


def _typed_ref(source_code: str, numbers: str) -> TypedRef:
    """Read "2.47", "2.47-48", or "2.47-2.48"."""
    values = [int(value) for value in re.findall(r"\d+", numbers)]
    first = (values[0], values[1])
    if len(values) == 2:
        last = first
    elif len(values) == 3:
        last = (values[0], values[2])
    else:
        last = (values[-2], values[-1])
    return TypedRef(source_code, first, max(first, last))


def _alias_map(session: Session) -> dict[str, str]:
    pairs = []
    for code, aliases in session.execute(select(Source.code, Source.aliases)):
        for alias in [code, *(aliases or [])]:
            key = text_key(alias)
            if key:
                pairs.append((key, code))
    pairs.sort(key=lambda pair: (-len(pair[0]), pair[1]))
    mapping: dict[str, str] = {}
    for key, code in pairs:
        mapping.setdefault(key, code)
    return mapping


def parse_reference(session: Session, text: str) -> ParsedRef | None:
    """Read a text as one reference to a verse. Return None if it is not one."""
    match = _PATTERN.match(text.strip().rstrip("।॥. \t\n"))
    if match is None:
        return None
    code = _alias_map(session).get(text_key(match["alias"]))
    chapter = int(match["chapter"])
    verse = int(match["verse"])
    if code is None or not 1 <= chapter <= MAX_NUMBER or not 1 <= verse <= MAX_NUMBER:
        return None
    return ParsedRef(code, chapter, verse)


def alias_key(alias: str) -> str:
    """Give the form of an alias for the comparison. The case, marks, and spaces do not count."""
    return text_key(alias).replace(" ", "")


def _joined_aliases(session: Session) -> dict[str, str]:
    return {alias_key(alias): code for alias, code in _alias_map(session).items()}


def _source_of(text: str, aliases: dict[str, str]) -> str | None:
    """Give the source code of an alias. Spaces and an honorific do not count."""
    key = alias_key(text)
    return aliases.get(key) or aliases.get(_HONORIFIC.sub("", key))


def _without_symbols_at_end(text: str) -> str:
    """Remove the emoji and the invisible characters at the end."""
    end = len(text)
    while end and (text[end - 1].isspace() or _is_symbol(text[end - 1])):
        end -= 1
    return text[:end]


def _is_symbol(char: str) -> bool:
    # A variation selector and a skin color are parts of an emoji.
    return unicodedata.category(char) in ("So", "Sk", "Cf") or "\ufe00" <= char <= "\ufe0f"


def strip_reference(session: Session, text: str) -> tuple[str, list[TypedRef]]:
    """Remove a reference at the start and at the end of a quote, for example "(BG 2.47)".

    A reference is a source alias with a chapter and a verse. All other words stay, because they
    are a part of the quote. A text that is only a reference stays as it is. The second value has
    the references that the user typed.
    """
    if not any(map(str.isdigit, text)):
        return text, []
    aliases = _joined_aliases(session)
    typed = []
    rest = text
    body = _without_symbols_at_end(text)
    numbers = _NUMBERS_AT_END.search(body)
    if numbers is not None:
        words = list(_WORD.finditer(body, 0, numbers.start()))[-MAX_ALIAS_WORDS:]
        for word in words:
            alias = body[word.start() : words[-1].end()]
            code = _source_of(alias, aliases)
            if code is not None:
                typed.append(_typed_ref(code, body[words[-1].end() : numbers.start("marks")]))
                # A mark that closes a quotation around the quote stays.
                marks = _SINGLE_MARK.findall(numbers["marks"])
                closing = marks[1:] if _SINGLE_MARK.search(alias) else marks
                rest = body[: word.start()].rstrip(_OPENING_MARKS + "*_~") + "".join(closing)
                break
    words = list(_WORD.finditer(rest))[:MAX_ALIAS_WORDS]
    for word in reversed(words):
        numbers = _NUMBERS_AT_START.match(rest, word.end())
        if numbers is None:
            continue
        alias = rest[words[0].start() : word.end()]
        code = _source_of(alias, aliases)
        if code is not None:
            typed.append(_typed_ref(code, numbers[0]))
            rest = rest[numbers.end() :]
            opening = _SINGLE_MARK.search(alias)
            if opening is not None:
                quoted = _AFTER_QUOTED.match(rest)
                if quoted is not None:
                    rest = rest[quoted.end() :]
                elif _SINGLE_MARK.fullmatch(rest.rstrip()[-1:]):
                    rest = opening[0] + rest
            break
    if any(char.isalpha() for char in rest):
        return rest, typed
    return text, []


def remove_reference(session: Session, text: str) -> str:
    """Give the quote without the reference at its start and its end."""
    return strip_reference(session, text)[0]


def _reference_end(text: str, position: int) -> int:
    """Give the end of the marks that come after a reference."""
    marks = _AFTER_REFERENCE.match(text, position)
    return marks.end() if marks else position


def find_references(session: Session, text: str) -> list[tuple[int, int, TypedRef]]:
    """Find each reference in a text. Give its start, its end, and its meaning."""
    if not any(map(str.isdigit, text)):
        return []
    aliases = _joined_aliases(session)
    words = list(_WORD.finditer(text))
    ends = [word.end() for word in words]
    found = []
    for numbers in _NUMBERS_ONLY.finditer(text):
        count = bisect_right(ends, numbers.start())
        near = words[max(0, count - MAX_ALIAS_WORDS) : count]
        if not near or any(map(str.isalnum, text[near[-1].end() : numbers.start()])):
            continue
        for word in near:
            alias = text[word.start() : near[-1].end()]
            code = _source_of(alias, aliases)
            if code is None:
                continue
            start, end = word.start(), _reference_end(text, numbers.end())
            while start and text[start - 1] in _BEFORE_REFERENCE:
                start -= 1
            if _SINGLE_MARK.search(alias):
                closing = _SINGLE_MARK.match(text, end)
                end = _reference_end(text, closing.end()) if closing else end
            found.append((start, end, _typed_ref(code, numbers[0])))
            break
    return found
