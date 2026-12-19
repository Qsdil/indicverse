import re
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
_NUMBERS_AT_END = re.compile(_NUMBERS + r"[\s)\]}.,।॥|\"”]*$", re.IGNORECASE)
_NUMBERS_AT_START = re.compile(_NUMBERS + r"[\s)\]}.,:–—-]*", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedRef:
    source_code: str
    chapter: int
    verse: int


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


def _is_source(text: str, aliases: set[str]) -> bool:
    """Tell if a text is a source alias. Spaces and an honorific do not count."""
    key = text_key(text).replace(" ", "")
    return key in aliases or _HONORIFIC.sub("", key) in aliases


def remove_reference(session: Session, text: str) -> str:
    """Remove a reference at the start and at the end of a quote, for example "(BG 2.47)".

    A reference is a source alias with a chapter and a verse. All other words stay, because they
    are a part of the quote. A text that is only a reference stays as it is.
    """
    aliases = {alias.replace(" ", "") for alias in _alias_map(session)}
    rest = text
    numbers = _NUMBERS_AT_END.search(rest)
    if numbers is not None:
        words = list(_WORD.finditer(rest, 0, numbers.start()))[-MAX_ALIAS_WORDS:]
        for word in words:
            if _is_source(rest[word.start() : words[-1].end()], aliases):
                rest = rest[: word.start()].rstrip(_OPENING_MARKS)
                break
    words = list(_WORD.finditer(rest))[:MAX_ALIAS_WORDS]
    for word in reversed(words):
        numbers = _NUMBERS_AT_START.match(rest, word.end())
        if numbers is not None and _is_source(rest[words[0].start() : word.end()], aliases):
            rest = rest[numbers.end() :]
            break
    return rest if any(char.isalpha() for char in rest) else text
