"""The strict comparison of a quote with a stored text (Rulings R38, R39, and R41).

The search key (to_key) joins letters, so that a search finds a text with errors. This module
does not join them: the avagraha, the visarga, and the nasals count. It accepts only a
different spelling of the same letters, for example an anusvara in place of a class nasal.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from indic_transliteration import sanscript

from app.modules.search.normalize import (
    _CAPITAL_IN_WORD,
    _DOT_ABOVE_M,
    _SLP1_LETTERS,
    _remove_marks,
    detect_script,
    text_key,
)

AVAGRAHA = "'"
_APOSTROPHES = "'’‘‛ʼ`´′"
_AVAGRAHA_FORMS = re.compile(f"([ऽ{_APOSTROPHES}])")
_SCRIPT_RUNS = re.compile(r"[ऀ-ॿ]+|[^ऀ-ॿ]+")
_NO_LETTERS = rf"((?:(?![{_APOSTROPHES}])[\W\d_])*)"
QUOTE_PAIR = re.compile(
    rf"^{_NO_LETTERS}[{_APOSTROPHES}](.*)[{_APOSTROPHES}]{_NO_LETTERS}$", re.DOTALL
)
# A colon and the characters that look the same.
_COLONS = "[:：꞉∶\ufe55\ufe13\u205a]"
# A joiner is not visible. A closing quotation mark can be between the word and the colon.
_AFTER_WORD = "\u200b-\u200d\u2060\ufeff\"”’'»"
# The last letters of a Devanagari word, possible spaces, and a colon.
_COLON = re.compile(rf"([ऀ-ॣॱ-ॿ]+)([\s{_AFTER_WORD}]*){_COLONS}")
_COLON_BEFORE_DANDA = re.compile(rf"(?<=[ऀ-ॣॱ-ॿ{_AFTER_WORD}]){_COLONS}(?=[।॥])")
_SPEAKER = re.compile("[उु]वाच$")
# These letters are not in IAST or Harvard-Kyoto, but SLP1 uses them for other letters.
_NOT_IN_LATIN = {"iast": set("wqfxz"), "latin": set("wqfx")}
_HK_CAPITALS = set("AIURMHGJTDNSL")

_CLASSES = {"N": "kKgGN", "Y": "cCjJY", "R": "wWqQR", "n": "tTdDn"}
# In a Latin text, "n" is the usual spelling of a nasal before these letters: "sango".
_LATIN_N_BEFORE = set("kKgGcCjJwWqQzSsh")
_FOREIGN = "\ufffd"
# The nukta and the Vedic accents are not different letters.
_SILENT_MARKS = set("\u093c\u0951\u0952\u0953\u0954")
# A vowel sign or a virama that has no consonant before it.
_ORPHAN_SIGN = re.compile(
    "(?<![\u0915-\u0939\u093c])[\u093a\u093b\u093e-\u094f\u0955-\u0957\u0962\u0963]"
)
# The blocks that have Latin letters in a circle, in a square, or in parentheses.
_ENCLOSED = re.compile("[\u2460-\u24ff\U0001f100-\U0001f1ff]")
_ENCLOSED_NAME = re.compile(r"\bLATIN (CAPITAL|SMALL) LETTER ([A-Z])$")


@dataclass(frozen=True)
class Letters:
    """The letters of a text.

    base has one character for each letter, with one value for all the nasals.
    options has the possible spellings of each letter. Two letters are equal if the base is
    equal and there is a common option.
    """

    words: list[str]
    base: str
    options: list[frozenset[str]]
    word_of: list[int]

    def starts_word(self, index: int) -> bool:
        return index == 0 or self.word_of[index - 1] != self.word_of[index]

    def ends_word(self, index: int) -> bool:
        return index == len(self.base) - 1 or self.word_of[index + 1] != self.word_of[index]


def _latin_case(word: str, keep_case: bool) -> str:
    """Remove the capitals that have no meaning in Harvard-Kyoto.

    A capital consonant at the start of a word is the start of a sentence (Ruling R22), but a
    capital vowel is a long vowel.
    """
    if keep_case:
        return "".join(char if char in _HK_CAPITALS else char.lower() for char in word)
    first = word[:1] if word[:1] in ("A", "I", "U") else word[:1].lower()
    return first + word[1:].lower()


def is_letter(char: str) -> bool:
    """Tell if a character is a letter or a sign that changes a letter."""
    category = unicodedata.category(char)
    if category == "Mn":
        # A variation selector is a part of an emoji.
        return char not in _SILENT_MARKS and not "\ufe00" <= char <= "\ufe0f"
    return category[0] == "L" or category == "Mc"


def has_letter(text: str) -> bool:
    return any(map(is_letter, text))


def plain_letters(text: str) -> str:
    """Replace each letter in a circle or in a square with the plain letter. Keep the length.

    Unicode has them as symbols, and the comparison ignores a symbol. But a reader sees a word.
    """
    return _ENCLOSED.sub(lambda match: _enclosed_letter(match[0]), text)


def _enclosed_letter(char: str) -> str:
    name = _ENCLOSED_NAME.search(unicodedata.name(char, ""))
    if name is None:
        return char
    return name[2] if name[1] == "CAPITAL" else name[2].lower()


def _slp1(run: str, script: str, keep_case: bool) -> list[str]:
    """Give the SLP1 letters of a run. A letter that SLP1 does not have stays as it is."""
    if script == "devanagari":
        if not "ऀ" <= run[0] <= "ॿ":
            return [_FOREIGN + char for char in run if is_letter(char)]
        run = _ORPHAN_SIGN.sub(_FOREIGN, run)
        text = sanscript.transliterate(run, sanscript.DEVANAGARI, sanscript.SLP1)
        foreign = set()
    else:
        run = run.lower() if script == "iast" else _latin_case(run, keep_case)
        foreign = _NOT_IN_LATIN[script]
        source = sanscript.IAST if script == "iast" else sanscript.HK
        if foreign & set(run.lower()):
            run = "".join(_FOREIGN if char.lower() in foreign else char for char in run)
        text = sanscript.transliterate(run, source, sanscript.SLP1)
    out = []
    for char in text:
        if char in _SLP1_LETTERS:
            out.append(char)
        elif char == _FOREIGN or is_letter(char):
            out.append(_FOREIGN + char)
    return out


@lru_cache(maxsize=1024)
def _without_mark(char: str) -> str:
    return _remove_marks(char) or " "


def _without_marks(text: str) -> str:
    return "".join(map(_without_mark, text))


def _word_letters(word: str, script: str, keep_case: bool) -> list[str]:
    word = unicodedata.normalize("NFC", word).translate(_DOT_ABOVE_M)
    word = "".join(char for char in word if unicodedata.category(char) != "Cf")
    out = []
    for part in _AVAGRAHA_FORMS.split(word):
        if _AVAGRAHA_FORMS.fullmatch(part):
            out.append(AVAGRAHA)
            continue
        # A mark splits the part: the "d" and the "h" of "tad-hitaM" are two letters.
        for piece in _without_marks(part).split():
            runs = _SCRIPT_RUNS.findall(piece) if script == "devanagari" else [piece]
            for run in runs:
                out.extend(_slp1(run, script, keep_case))
    return out


def _options(letters: list[str], index: int, script: str) -> tuple[str, frozenset[str]]:
    """Give the base and the possible spellings of one letter of a word."""
    letter = letters[index]
    if letter.startswith(_FOREIGN):
        return _FOREIGN, frozenset((letter,))
    following = letters[index + 1] if index + 1 < len(letters) else ""
    if letter in ("m", "M"):
        # "म्" and "ं" are two spellings of one letter.
        spellings = {"M"}
    elif letter in _CLASSES:
        spellings = {letter}
        if following and following in _CLASSES[letter]:
            spellings.add("M")
        if letter == "n" and script != "devanagari" and following in _LATIN_N_BEFORE:
            spellings.add("M")
    else:
        return letter, frozenset((letter,))
    return "M", frozenset(spellings)


def parse_letters(text: str) -> Letters:
    """Find the letters of a text and the word of each letter. Words are between spaces."""
    words = text.split()
    cleaned = _without_marks(text)
    script = detect_script(cleaned)
    keep_case = _CAPITAL_IN_WORD.search(cleaned) is not None
    parts = [_word_letters(word, script, keep_case) for word in words]
    base, options, word_of = [], [], []
    for number, part in enumerate(parts):
        for index in range(len(part)):
            one, spellings = _options(part, index, script)
            base.append(one)
            options.append(spellings)
            word_of.append(number)
    return Letters(words, "".join(base), options, word_of)


def _visarga(match: re.Match[str]) -> str:
    word, space = match.groups()
    # "उवाच:" is a speaker line. Its colon is punctuation.
    return match[0] if _SPEAKER.search(word) else f"{word}{space}ः"


def user_readings(text: str) -> list[Letters]:
    """Give the possible readings of a user text. The first one is the most probable.

    A pair of quotation marks at the ends looks the same as two avagrahas. A colon after a
    Devanagari word is a visarga, but immediately before a danda it can be punctuation. The
    replacements keep the words, so that the word numbers stay the same.
    """
    texts = []
    for one in (QUOTE_PAIR.sub(r'\1"\2"\3', text), text):
        texts += [
            _COLON.sub(_visarga, one),
            _COLON.sub(_visarga, _COLON_BEFORE_DANDA.sub("", one)),
        ]
    return [parse_letters(one) for one in dict.fromkeys(texts)]


def find_part(user: Letters, stored: Letters) -> int | None:
    """Find the user letters in the stored letters. The part starts and ends at a word limit."""
    size = len(user.base)
    if not size:
        return None
    start = stored.base.find(user.base)
    while start != -1:
        if (
            stored.starts_word(start)
            and stored.ends_word(start + size - 1)
            and all(user.options[i] & stored.options[start + i] for i in range(size))
        ):
            return start
        start = stored.base.find(user.base, start + 1)
    return None


@dataclass(frozen=True)
class Span:
    """The place of a quote in a stored text."""

    start: int
    end: int
    at_start: bool
    at_end: bool


def part_span(readings: list[Letters], stored: Letters, body: int = 0) -> Span | None:
    """Find a user text in a stored Sanskrit text. body is the first letter after the speaker."""
    for user in readings:
        start = find_part(user, stored)
        if start is not None:
            end = start + len(user.base)
            return Span(start, end, start in (0, body), end == len(stored.base))
    return None


def is_part(user_text: str, stored_text: str) -> bool:
    """Tell if the stored Sanskrit text contains all the letters and words of the user text."""
    return part_span(user_readings(user_text), parse_letters(stored_text)) is not None


def _plain_words(text: str) -> str:
    # A joiner is not visible, so it does not split a word.
    visible = "".join(char for char in text if unicodedata.category(char) != "Cf")
    return f" {text_key(visible)} "


def word_span(user_text: str, stored_text: str) -> Span | None:
    """Find a user text in a stored translation. All its words must be there in sequence.

    The spaces count here: "in action" and "inaction" are different words.
    """
    user, stored = _plain_words(user_text), _plain_words(stored_text)
    start = stored.find(user) if user.strip() else -1
    if start == -1:
        return None
    # The space after the last word is also the space before the next word.
    end = start + len(user) - 1
    return Span(start, end, start == 0, end == len(stored) - 1)


def is_word_part(user_text: str, stored_text: str) -> bool:
    """Tell if a stored translation contains all the words of the user text in sequence."""
    return word_span(user_text, stored_text) is not None
