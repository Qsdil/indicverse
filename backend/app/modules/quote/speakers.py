"""Find the lines that have only a speaker, for example "अर्जुन उवाच" or "Krishna said:"."""

import re
from collections.abc import Sequence
from functools import lru_cache

from app.modules.search.letters import find_part, parse_letters, user_readings
from app.modules.search.normalize import text_key

SPEECH = re.compile(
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


# Stored texts repeat for each part. Do not parse them again.
stored_letters = lru_cache(maxsize=1024)(parse_letters)


def has_speaker(padas: Sequence[str]) -> bool:
    return len(padas) > 1 and is_speaker_line(padas[0])


def _same_letters(first: str, second: str) -> bool:
    stored = stored_letters(second)
    return any(
        len(reading.base) == len(stored.base) and find_part(reading, stored) == 0
        for reading in user_readings(first)
    )


@lru_cache(maxsize=1024)
def person_of(text: str) -> str | None:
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
    if len(text) > 100 or not SPEECH.search(text):
        return False
    if person_of(text) is not None:
        return True
    base = parse_letters(text).base
    return len(base) <= MAX_SPEAKER_LETTERS and _UVACA.search(base) is not None


def same_speaker(line: str, stored_line: str) -> bool:
    person = person_of(line)
    if person is not None and person == person_of(stored_line):
        return True
    return _same_letters(line, stored_line)
