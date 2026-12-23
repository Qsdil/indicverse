"""Guards for the text of the LLM. The LLM never writes verse text.

A run is a sequence of words of one script that can be a quote of a source. First, the guard
finds the longest sequences of words of a run that have the same letters (to_key) as a part of
an allowed passage. If the words next to such a sequence continue the passage with a change,
the guard removes the changed quote. Else the sequence stays, and the guard examines only the
other words:

- English answer: each Devanagari run of 2 words or more.
- Hindi answer: a Devanagari run of 2 words or more, if it is in quotation marks, has a verse
  end after it, or is near to an allowed passage.
- IAST: a run of 3 words or more, if 2 words or more have diacritics. With 1 such word, the run
  must be in quotation marks, have a verse end after it, or be near to an allowed passage.
"""

import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz

from app.modules.search.normalize import _NASAL_BEFORE_CONSONANT, detect_script, to_key

log = logging.getLogger(__name__)

# A run with this match score, or more, is near to a passage.
NEAR_RATIO = 60
# A shorter key is too short for a useful match score.
NEAR_MIN_KEY_LEN = 12
# A shorter exact sequence does not show that the words come from a passage.
ANCHOR_MIN_KEY_LEN = 5
# The words next to an exact sequence continue the passage if they have this match score.
NEXT_RATIO = 65
# The maximum number of words that one step of the continuation examines.
NEXT_WORDS = 4

# Devanagari without the danda and the digits.
_DEVA = r"\u0900-\u0963\u0971-\u097f"
_LATIN = r"[A-Za-z\u00c0-\u024f\u0300-\u036f\u1e00-\u1eff]"
_WORD = re.compile(
    rf"(?P<dev>[{_DEVA}][{_DEVA}\u200c\u200d]*)|(?P<latin>{_LATIN}+(?:['’-]{_LATIN}+)*)"
)
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”|‘[^’]*’|«[^»]*»')
_VERSE_END = re.compile(r"॥|[।|]{2}")
# Only spaces, numbers, and dandas can be between a run and its verse end.
_MARKED = re.compile(r"[\s\d।|.–-]{0,20}?(?:॥|\|\|)")
_QUOTE_MARK = re.compile('["“”«»‘]')
_PUNCTUATION = re.compile(r"[.,;:!?()\[\]—–]")

# These words show that a Devanagari text is Hindi. Sanskrit verses do not use them.
_HINDI = frozenset(
    "है हैं था थी थे में और नहीं लिए चाहिए होता होती होते करता करती करते इस उस "
    "ने कहा कहते बताते अर्थात यानी यानि इसलिए इसका इसमें हमें अपना अपने करें करना".split()
)
# In a Hindi answer, these words also end a run.
_HINDI_BREAKS = _HINDI | frozenset("का के की को से पर भी तो ही जो कि यह ये वह".split())
# English words that are not IAST words. They end an IAST run. This list and _ENGLISH_SHAPE
# keep usual English text out of a run. "he", "me", "so", and "i" are also Sanskrit words.
_ENGLISH = frozenset(
    """
a about above according act action actions after again all also although always am among an and
another answer any are arjuna's around as ask asks at attention author away back be because been
before being below best better between book both bring brings but by call called calls came can
case cause central chapter claim claims clear come comes comment commentary commentator concept
consider context could day declares deep describe described describes desire detail devotee
devotion did die different discuss discusses do does doctrine done down duty each edition else
emphasise emphasises emphasize emphasizes end english even every example explain explained
explains express fact faith famous fear final find first follow followed follows for form found
freedom from fruit full further gave general gita's give given gives god good great had has have
he's her here him himself his hold how however human if important in indeed instruct instructs
interpret interpretation into introduces is it it's its just keep know knowledge known knows
later lead leads learn less let life like line lines links lord made main major make makes man
many may mean meaning means might mind more most much must name named names nature near need
never new next no not note notes now of off often on once one only open or order other others
our out over own part passage path peace people perform person phrase place point points
practice praise present quote quoted quotes rather read reader reads reason refer refers reject
rejects remain remains render renders result results right said same sanskrit say says scholar
scholars school schools second see seeker seen self sense set shall she shloka should show shows
since so soul speak such speaks spoken state stated states still student study such suggest
suggests summary take taken takes talks teach teacher teaches teaching tells term terms text
than that that's the their them then there therefore these they thing things think this those
though thought through thus time to today told tradition translate translates translation true
truth two under understand understands until up upon urge urges us use used uses verse verses
very view views was way we well were what when where whether which while who whole whom whose
why will wise with within without word words work world would write writes wrote yet you your
""".split()
)
# Forms that no Sanskrit word has: some letters, some pairs of vowels, and some endings.
_ENGLISH_SHAPE = re.compile(
    r"[fqwxz]|ea|ee|oo|ou|ie|ei|oa|ue|ui|eo|(?:ly|ing|ed|tion|tions|ck|ll|gh|ght|ness|ment|ers)$"
)


@dataclass
class GuardResult:
    text: str
    removed: list[str]


@dataclass
class _Word:
    start: int
    end: int
    text: str


@dataclass
class _Run:
    script: str
    quote: int | None
    words: list[_Word]


def _is_english(word: str) -> bool:
    """Tell if a Latin word is surely not IAST."""
    if detect_script(word) == "iast":
        return False
    return any(
        part in _ENGLISH
        or part.removesuffix("s") in _ENGLISH
        or _ENGLISH_SHAPE.search(part) is not None
        for part in word.lower().removesuffix("'s").removesuffix("’s").split("-")
    )


def _runs(text: str, hindi: bool) -> list[_Run]:
    """Divide the words of the text into runs."""
    quotes = [match.span() for match in _QUOTED.finditer(text)]
    runs: list[_Run] = []
    current: _Run | None = None
    index = 0
    for match in _WORD.finditer(text):
        word = match.group()
        script = str(match.lastgroup)
        while index < len(quotes) and quotes[index][1] <= match.start():
            index += 1
        quote = index if index < len(quotes) and quotes[index][0] < match.start() else None
        stop = (
            _is_english(word)
            if script == "latin"
            else hindi and quote is None and word in _HINDI_BREAKS
        )
        if stop:
            current = None
            continue
        if current is not None:
            gap = text[current.words[-1].end : match.start()]
            if (
                current.script != script
                or current.quote != quote
                or _VERSE_END.search(gap)
                or _QUOTE_MARK.search(gap)
                # A letter of a different script.
                or any(unicodedata.category(char)[0] == "L" for char in gap)
                or (script == "latin" and _PUNCTUATION.search(gap))
                or (hindi and quote is None and (_PUNCTUATION.search(gap) or "।" in gap))
            ):
                current = None
        if current is None:
            current = _Run(script, quote, [])
            runs.append(current)
        current.words.append(_Word(match.start(), match.end(), word))
    return runs


@lru_cache(maxsize=4096)
def _word_key(word: str) -> str:
    return to_key(word)


def _join(keys: list[str]) -> str:
    """Join the keys of words. The nasal rule of to_key looks across a space."""
    return _NASAL_BEFORE_CONSONANT.sub("M", " ".join(keys)).replace(" ", "")


def _anchors(keys: list[str], passages: list[str]) -> list[tuple[int, int, int]]:
    """Find the sequences of words that are a part of a passage. Give the longest first."""
    found = []
    last_end = 0
    for i in range(len(keys)):
        j = i
        while j < len(keys) and any(_join(keys[i : j + 1]) in other for other in passages):
            j += 1
        length = len(_join(keys[i:j]))
        if j > last_end and length >= ANCHOR_MIN_KEY_LEN:
            found.append((length, i, j))
            last_end = j
    return sorted(found, reverse=True)


def _next_to(
    text: str,
    run: _Run,
    hindi: bool,
    keys: list[str],
    free: list[bool],
    passage: str,
    index: int,
    position: int,
    step: int,
) -> tuple[int, bool]:
    """Extend a quote from the word `index` in the direction `step` (1 or -1).

    `position` is the place in the passage where the quote stops. Give the next word that is
    not a part of the quote, and tell if a part of the extension is a change of the passage.
    """
    changed = False
    while 0 <= index < len(keys) and free[index]:
        left = passage[position:] if step == 1 else passage[:position]
        if not left:
            break
        for count in range(1, NEXT_WORDS + 1):
            first, last = sorted((index, index + step * (count - 1)))
            if first < 0 or last >= len(keys) or not all(free[first : last + 1]):
                continue
            key = _join(keys[first : last + 1])
            part = left[: len(key)] if step == 1 else left[-len(key) :]
            if key == part or (len(key) >= 4 and fuzz.ratio(key, part) >= NEXT_RATIO):
                changed = changed or key != part
                index += step * count
                position += step * len(part)
                break
        else:
            # A Sanskrit word that only a space divides from a part of a verse belongs to it.
            word, other = run.words[index], run.words[index - step]
            gap = text[min(word.end, other.end) : max(word.start, other.start)]
            sanskrit = not hindi if run.script == "dev" else detect_script(word.text) == "iast"
            if gap.strip() or not sanskrit:
                break
            changed = True
            position += step * min(len(keys[index]), len(left))
            index += step
    return index, changed


def _is_near(key: str, allowed: list[str]) -> bool:
    if len(key) < NEAR_MIN_KEY_LEN:
        return False
    return any(
        (fuzz.partial_ratio if len(key) <= len(other) else fuzz.ratio)(key, other) >= NEAR_RATIO
        for other in allowed
    )


def _must_remove(text: str, run: _Run, hindi: bool, allowed: list[str]) -> bool:
    """Examine words that are not a part of an exact quote."""
    if run.script == "dev":
        if len(run.words) < 2:
            return False
        strict = not hindi
    else:
        marked_words = sum(detect_script(word.text) == "iast" for word in run.words)
        if len(run.words) < 3 or not marked_words:
            return False
        strict = marked_words >= 2
    key = _join([_word_key(word.text) for word in run.words])
    if not key or any(key in other for other in allowed):
        return False
    return (
        strict
        or run.quote is not None
        or _MARKED.match(text, run.words[-1].end) is not None
        or _is_near(key, allowed)
    )


def _bad_parts(text: str, run: _Run, hindi: bool, allowed: list[str]) -> list[list[_Word]]:
    """Give the sequences of words of a run that the guard must remove."""
    keys = [_word_key(word.text) for word in run.words]
    free = [True] * len(keys)
    bad = []
    for _, i, j in _anchors(keys, allowed):
        if not all(free[i:j]):
            continue
        anchor = _join(keys[i:j])
        free[i:j] = [False] * (j - i)
        for passage in allowed:
            position = passage.find(anchor)
            if position < 0:
                continue
            end, changed_after = _next_to(
                text, run, hindi, keys, free, passage, j, position + len(anchor), 1
            )
            start, changed_before = _next_to(
                text, run, hindi, keys, free, passage, i - 1, position, -1
            )
            words = run.words[start + 1 : end]
            if (changed_after or changed_before) and len(
                _join(keys[start + 1 : end])
            ) >= NEAR_MIN_KEY_LEN:
                free[start + 1 : end] = [False] * len(words)
                bad.append(words)
                break
    # Examine each sequence of words that is not a part of a quote.
    rest: list[_Word] = []
    for word, is_free in zip([*run.words, None], [*free, False], strict=True):
        if is_free and word is not None:
            rest.append(word)
        elif rest:
            if _must_remove(text, _Run(run.script, run.quote, rest), hindi, allowed):
                bad.append(rest)
            rest = []
    return bad


def _quotes(text: str, allowed: list[str]) -> list[tuple[int, int]]:
    """Give the place of each quote that is not a part of an allowed passage."""
    keys = [to_key(passage) for passage in dict.fromkeys(allowed)]
    hindi = any(match.group("dev") in _HINDI for match in _WORD.finditer(text))
    return sorted(
        (words[0].start, words[-1].end)
        for run in _runs(text, hindi)
        for words in _bad_parts(text, run, hindi, keys)
    )


def has_source_text(text: str) -> bool:
    """Tell if a text has a quote of a source."""
    return bool(_quotes(unicodedata.normalize("NFC", text), []))


def guard_source_text(text: str, allowed: list[str]) -> GuardResult:
    """Remove each quote of a source that is not a part of an allowed passage."""
    text = unicodedata.normalize("NFC", text)
    spans = _quotes(text, allowed)
    kept, removed, position = [], [], 0
    for start, end in spans:
        part = text[start:end]
        removed.append(part)
        kept.append(text[position:start])
        position = end
        # The log never has the text. It can have data of a user.
        log.warning(
            "llm.guard_removed length=%d sha256=%s",
            len(part),
            hashlib.sha256(part.encode()).hexdigest(),
        )
    kept.append(text[position:])
    return GuardResult("".join(kept), removed)
