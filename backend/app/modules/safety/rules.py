"""The topics and the match of a safety rule with a text.

A rule of the kind "near" has one regular expression on each line. It matches if each line
matches, in any sequence, and the matches are not more than NEAR_GAP characters apart.
"""

import re
import unicodedata
from functools import lru_cache
from typing import Literal, get_args

Topic = Literal[
    "cure",
    "dose",
    "investment",
    "death_prediction",
    "illness_prediction",
    "disaster_prediction",
    "harmful_tantra",
    "coercion",
    "self_harm",
    "abuse",
    "stop_medicine",
]
TOPICS: tuple[Topic, ...] = get_args(Topic)

# The topic of the rules that show a need for care. It never blocks a text.
DISTRESS = "distress"
# The topic of the words of death or harm. It never blocks a text. A text that also has the topic
# "dose" needs care (Ruling K94). Alone, it opens only the procedures that have no blocked topic, no
# amount, and no medicine in their texts (Rulings K99 and K104).
HARM = "harm"
# The topic of the rules that find a dose question. A match gives the topic "dose". These rules do
# not examine an item: they could hide a rule that a person approved.
DOSE_QUESTION = "dose_question"
NEAR_GAP = 60
_SENTENCE_END = re.compile(r"[.!?।॥]")
# The letters, digits, and vowel signs of a word. "\b" of re does not know the vowel signs:
# it finds a limit in the middle of a Hindi word. The danda is not a part of a word.
_WORD = r"a-z0-9_\u0900-\u0963\u0971-\u097f"
# The nukta goes away, and the chandrabindu becomes an anusvara. Hindi writers use both forms.
_HINDI_FORMS = str.maketrans({"\u093c": None, "\u0901": "\u0902", "’": "'", "‘": "'"})


def _fold(text: str) -> str:
    return unicodedata.normalize("NFD", text).translate(_HINDI_FORMS)


def fold_text(text: str) -> str:
    """Make one form of a text, so that a small change does not pass a rule."""
    text = _fold(unicodedata.normalize("NFKC", text)).casefold()
    # A format character, for example a zero width space, is not visible.
    text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    return unicodedata.normalize("NFC", " ".join(text.split()))


@lru_cache(maxsize=None)
def compile_rule(pattern: str, kind: str) -> re.Pattern[str]:
    """Compile a rule one time. A match starts and ends at a word limit."""
    body = unicodedata.normalize("NFC", _fold(pattern))
    if kind == "phrase":
        body = re.escape(body.casefold())
    return re.compile(f"(?<![{_WORD}])(?:{body})(?![{_WORD}])")


def _near(groups: list[str], text: str) -> bool:
    found = sorted(
        (match.start(), match.end(), number)
        for number, group in enumerate(groups)
        for match in compile_rule(group, "regex").finditer(text)
    )
    # The end of the last match of each group. The last one gives the smallest distance.
    ends: dict[int, int] = {}
    for start, end, number in found:
        ends[number] = end
        if len(ends) == len(groups) and start - min(ends.values()) <= NEAR_GAP:
            return True
    return False


def matches(topic: str, pattern: str, kind: str, text: str) -> bool:
    """Tell if a rule matches a folded text."""
    if kind != "near":
        return compile_rule(pattern, kind).search(text) is not None
    # A risk to the writer can be in two sentences: "I am alone. Death is better."
    # For the other topics, the words of a group must be in one sentence.
    whole = topic in ("self_harm", DISTRESS)
    parts = [text] if whole else _SENTENCE_END.split(text)
    return any(_near(pattern.split("\n"), part) for part in parts)
