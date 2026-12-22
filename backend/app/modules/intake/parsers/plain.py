import re
from collections.abc import Collection

from app.modules.intake.parsers.models import ParsedPassage, ParseIssue, ParseResult
from app.modules.search.letters import is_letter

_MARK = r"(?:॥|।।|\|\|)"
# A number has a maximum of four digits. A longer number is a bad reference.
_NUMBER = r"([0-9\u0966-\u096f]{1,4})"
_MARKER = re.compile(rf"{_MARK}\s*{_NUMBER}\s*[.\-\u2013]\s*{_NUMBER}\s*{_MARK}")
# Text that looks like a marker: a mark, number characters with a digit, and then a mark or
# something else. It can be a bad marker, for example a range or a missing closing mark.
_CHARS = r"[0-9\u0966-\u096fA-Za-z._\u2013 \t-]"
_DIGIT = r"[0-9\u0966-\u096f]"
# The possessive quantifiers (*+, ++) prevent a slow search in a long row of spaces or digits.
_CANDIDATE = re.compile(rf"{_MARK}\s*+(?={_CHARS}*{_DIGIT}){_CHARS}++(?:\s*+{_MARK})?+")
# Two verse marks with a digit between them and no mark in the text between: a number that is
# inside the text of a verse, for example a title with a number or the number of a verse.
_INNER_NUMBER = re.compile(
    rf"{_MARK}(?:(?!{_MARK}|{_DIGIT}).)*+{_DIGIT}(?:(?!{_MARK}).)*+{_MARK}", re.DOTALL
)
_MARK_CHARS = "।॥|"
# A pada ends after a danda, or after a run of dandas. The verse mark ॥ does not divide the padas.
_DANDA = re.compile(r"(?<=।)(?!।)")


def parse_plain(text: str, source_code: str) -> ParseResult:
    """Read verses from plain text. A marker such as ॥ 2.47 ॥ ends each verse."""
    return parse_lines(split_lines(text), source_code, None)


def split_lines(text: str) -> list[str]:
    """Divide text at a line feed, a carriage return, or both. A form feed does not divide it."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def parse_lines(
    lines: list[str],
    source_code: str,
    pages: list[int] | None,
    *,
    cut_start: bool = False,
    cut_end: bool = False,
    gaps: Collection[int] = (),
) -> ParseResult:
    """Read verses from lines. The list `pages` gives the page number of each line.

    If cut_start is true, the first verse can start before the first line. If cut_end is true,
    the last verse can end after the last line. A cut verse gives the issue `check_text`.
    A line number in `gaps` shows that text is missing there. The next verse is then a cut verse.
    """
    result = ParseResult()
    # Each item is a line number and the text of the line that is not in a verse yet.
    pending: list[tuple[int, str]] = []
    for number, line in enumerate(lines, start=1):
        rest = line
        cut_start = cut_start or number in gaps
        while (candidate := _CANDIDATE.search(rest)) is not None:
            pending.append((number, rest[: candidate.start()]))
            rest = rest[candidate.end() :]
            marker = _MARKER.fullmatch(candidate[0])
            if marker is None:
                shown = " ".join([text.strip() for _, text in pending if text.strip()])
                result.issues.append(
                    ParseIssue(
                        _first_line(pending, number),
                        "bad_reference",
                        f"{shown} {candidate[0]}".strip(),
                    )
                )
                pending = []
                continue
            chapter, verse = int(marker[1]), int(marker[2])
            # The issues from this point are about this verse.
            known = len(result.issues)
            padas = _padas(pending, result)
            first = _first_line(pending, number)
            if _has_blank_between(pending) or (cut_start and padas):
                result.issues.append(ParseIssue(first, "check_text", _first_text(pending)))
            if padas and (inner := _INNER_NUMBER.search(" ".join(t for _, t in pending))):
                # P23: the text can hold the end of a verse. A person decides.
                result.issues.append(ParseIssue(first, "check_text", inner[0]))
            passage = ParsedPassage(
                ref=f"{source_code} {chapter}.{verse}",
                chapter=chapter,
                verse=verse,
                padas=padas,
                page_number=pages[first - 1] if pages else None,
                pages=_pages(pending, number, pages) if pages else [],
            )
            if padas:
                passage.add_codes([issue.code for issue in result.issues[known:]])
                result.add(passage, number)
            else:
                result.issues.append(ParseIssue(number, "empty_verse", marker[0]))
            pending, cut_start = [], False
        pending.append((number, rest))
    for number, text in pending:
        if _has_letters(text):
            result.issues.append(ParseIssue(number, "no_reference", text.strip()))
    if cut_end and _first_text(pending):
        result.issues.append(
            ParseIssue(_first_line(pending, len(lines)), "check_text", _first_text(pending))
        )
    return result


def ends_in_verse(text: str) -> bool:
    """Tell if the text has letters after its last correct marker."""
    found = False
    for line in split_lines(text):
        end = 0
        for marker in _MARKER.finditer(line):
            found, end = False, marker.end()
        found = found or _has_letters(line[end:])
    return found


def _pages(pending: list[tuple[int, str]], marker_line: int, pages: list[int]) -> list[int]:
    """Give each page that has text of the verse or its marker, in order."""
    lines = [n for n, text in pending if _has_letters(text)]
    return list(dict.fromkeys(pages[n - 1] for n in [*lines, marker_line]))


def _first_line(pending: list[tuple[int, str]], default: int) -> int:
    return next((n for n, text in pending if _has_letters(text)), default)


def _first_text(pending: list[tuple[int, str]]) -> str:
    return next((text.strip() for _, text in pending if _has_letters(text)), "")


def _has_blank_between(pending: list[tuple[int, str]]) -> bool:
    """Find a blank line between two lines of text that belong to one verse."""
    lines = [n for n, text in pending if _has_letters(text)]
    if len(lines) < 2:
        return False
    return any(not text.strip() and lines[0] < n < lines[-1] for n, text in pending)


def _has_letters(text: str) -> bool:
    return any(is_letter(char) for char in text)


def _padas(pending: list[tuple[int, str]], result: ParseResult) -> list[str]:
    """Divide the lines into padas. A part with no letter, but with a digit or sign, is an issue."""
    padas = []
    for number, line in pending:
        for part in _DANDA.split(line):
            part = part.strip()
            if _has_letters(part):
                padas.append(part)
            elif part.strip(_MARK_CHARS + " \t"):
                result.issues.append(ParseIssue(number, "check_text", part))
    return padas
