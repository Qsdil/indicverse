"""Find the lines of a page that belong to a removed text (Ruling K65).

A purge has no undo. So a line goes away only if all of it belongs to the removed text and to no
other text. A similar line that stays is not clear, and a person must read it.
"""

import re
import unicodedata
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from app.modules.search.normalize import text_key

# A shorter line can be equal to a line of a different text by accident.
MIN_LINE = 8
# The similarity of a line to the removed text. The OCR makes errors.
LINE_SIMILARITY = 80
# The number of adjacent letters that the OCR does not read wrong together.
FOREIGN_LETTERS = 4
# A line that names only a speaker: "अर्जुन उवाच", "arjuna uvāca", "The Blessed Lord said:".
_SPEAKER = re.compile(r"(?:\S+ ){0,4}\S*(?:[उु]वाच|uvaca|said|spoke|spake|बोले|कहा)")
MAX_SPEAKER = 40


@dataclass(frozen=True)
class PageLines:
    """The lines that a purge removes, and the lines that stay but are not clear."""

    removed: list[str]
    unclear: list[str]


def is_speaker_line(text: str) -> bool:
    """Tell if a line has only the name of a speaker. Many verses have the same line."""
    key = text_key(text)
    return len(key) <= MAX_SPEAKER and _SPEAKER.fullmatch(key) is not None


def _letters(text: str) -> str:
    """Give the letters only. The OCR adds and loses spaces, and a verse number has no meaning."""
    return "".join(c for c in text_key(text) if c != " " and unicodedata.category(c) != "Nd")


def _score(line: str, text: str) -> float:
    """Compare the full line with the part of the text that is nearest to it."""
    if len(line) > len(text):
        return fuzz.ratio(line, text)
    return fuzz.partial_ratio(line, text)


def _has_foreign_letters(line: str, text: str) -> bool:
    """Tell if the line has adjacent letters that are not in the text at this place."""
    start, end = 0, len(text)
    if len(line) <= len(text):
        found = fuzz.partial_ratio_alignment(line, text)
        if found is None:
            return True
        # A lost letter moves the end of the part.
        start = max(0, found.dest_start - FOREIGN_LETTERS)
        end = found.dest_end + FOREIGN_LETTERS
    same = [False] * len(line)
    for step in Levenshtein.opcodes(line, text[start:end]):
        # One equal letter between two errors is an accident.
        if step.tag == "equal" and step.src_end - step.src_start > 1:
            same[step.src_start : step.src_end] = [True] * (step.src_end - step.src_start)
    marks = "".join("." if good else "x" for good in same)
    return "x" * FOREIGN_LETTERS in marks


def _errors(line: str, text: str) -> int:
    """Count the wrong, lost, and added letters of the line against its best place in the text.

    `_score` uses a part with the length of the line. So it cannot compare two places exactly, if
    the line has a lost letter. This is the search of Myers: one bit for each letter of the line.
    """
    full, last = (1 << len(line)) - 1, 1 << (len(line) - 1)
    places: dict[str, int] = {}
    for index, char in enumerate(line):
        places[char] = places.get(char, 0) | 1 << index
    more, fewer, errors = full, 0, len(line)
    best = errors
    for char in text:
        equal = places.get(char, 0)
        down = equal | fewer
        across = ((((equal & more) + more) ^ more) | equal) & full
        plus, minus = fewer | (full & ~(across | more)), more & across
        errors += bool(plus & last) - bool(minus & last)
        plus, minus = plus << 1 & full, minus << 1 & full
        more, fewer = minus | (full & ~(down | plus)), plus & down
        best = min(best, errors)
    return best


def _joints(line: str, text: str, other: str) -> tuple[str, str]:
    """Give the two places where one of the texts ends and the other one starts."""
    size = 2 * len(line)
    return text[-size:] + other[:size], other[-size:] + text[:size]


def _belongs(line: str, own: str, others: Collection[str]) -> bool:
    """Tell if all of the line belongs to its own text, and to no other text."""
    errors = _errors(line, own)
    return (
        not _has_foreign_letters(line, own)
        and all(errors < _errors(line, text) for text in others)
        # A part of a different text at the start or at the end gives fewer errors here.
        and all(errors <= _errors(line, joint) for t in others for joint in _joints(line, own, t))
    )


def _has_part(
    line: str, own_texts: Collection[str], own_parts: Collection[str], others: Collection[str]
) -> bool:
    """Tell if a part of the line is possibly from the removed texts."""
    if len(line) >= MIN_LINE and any(
        fuzz.partial_ratio(line, part) >= LINE_SIMILARITY for part in own_parts
    ):
        return True
    known = max((_score(line, text) for text in others), default=0.0)
    return any(
        _score(line, joint) > max(known, LINE_SIMILARITY)
        for own in own_texts
        for other in others
        for joint in _joints(line, own, other)
    )


def divide_lines(
    lines: Iterable[str], removed: Collection[str], parts: Collection[str], others: Collection[str]
) -> PageLines:
    """Divide the lines that are similar to the removed texts. The other lines are in no list.

    `parts` are the parts of the removed texts. `others` are the texts that stay: they can be on
    the same page, or before or after the removed text.
    """
    own_texts = {key for key in map(_letters, removed) if key}
    own_parts = {key for key in map(_letters, parts) if len(key) >= MIN_LINE}
    other_texts = {key for key in map(_letters, others) if key}
    gone, unclear = [], []
    for line in sorted(set(lines)):
        key = _letters(line)
        if not key or not own_texts:
            continue
        own = max(own_texts, key=lambda text: _score(key, text))
        score = _score(key, own)
        if (
            len(key) >= MIN_LINE
            and score >= LINE_SIMILARITY
            and not is_speaker_line(line)
            and _belongs(key, own, other_texts)
        ):
            gone.append(line)
        elif score >= LINE_SIMILARITY or _has_part(key, own_texts, own_parts, other_texts):
            unclear.append(line)
    return PageLines(gone, unclear)
