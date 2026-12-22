"""The analysis of the words of a text. A developer can select a different class."""

import importlib
import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.modules.register.models import NOT_STATED
from app.modules.search.letters import has_letter
from app.modules.search.normalize import to_key
from app.modules.words.models import Dictionary, DictionaryEntry

logger = logging.getLogger(__name__)
# Divide after a danda, if text follows without a space. A text in Latin letters has the danda
# as "|". A hyphen does not divide a word.
_AFTER_DANDA = re.compile(r"(?<=[।॥|])(?=[^।॥|])")


@dataclass
class WordForm:
    form: str
    lemma: str
    grammar: str
    entries: list[dict[str, Any]]


class WordAnalyzer(Protocol):
    def analyze(self, text: str) -> list[WordForm]: ...


def _core(word: str) -> str:
    """Remove the danda, the digits, and the punctuation at the two edges of the word."""

    def is_part(char: str) -> bool:
        return unicodedata.category(char)[0] in "LM"

    start, end = 0, len(word)
    while start < end and not is_part(word[start]):
        start += 1
    while end > start and not is_part(word[end - 1]):
        end -= 1
    return word[start:end]


class DictionaryAnalyzer:
    """Divide a text at the spaces and the dandas. Look for the key of each word."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def analyze(self, text: str) -> list[WordForm]:
        parts = [part for token in text.split() for part in _AFTER_DANDA.split(token)]
        words = [(word, _core(word)) for word in parts]
        keyed = [(word, to_key(core) if has_letter(core) else "") for word, core in words]
        keyed = [(word, key) for word, key in keyed if has_letter(word)]
        keys = {key for _, key in keyed if key}
        found: dict[str, list[dict[str, Any]]] = {}
        if keys:
            rows = self.session.execute(
                select(DictionaryEntry, Dictionary.code)
                .join(Dictionary, Dictionary.id == DictionaryEntry.dictionary_id)
                .where(DictionaryEntry.key_slp1.in_(keys))
                .order_by(Dictionary.code, Dictionary.created_at, DictionaryEntry.line)
            )
            for entry, code in rows:
                found.setdefault(entry.key_slp1, []).append(
                    {
                        "dictionary": code,
                        "headword": entry.headword_dev,
                        "grammar": entry.grammar,
                        "senses": entry.senses,
                    }
                )
        return [self._form(word, found.get(key, [])) for word, key in keyed]

    @staticmethod
    def _form(word: str, entries: list[dict[str, Any]]) -> WordForm:
        if not entries:
            return WordForm(word, NOT_STATED, NOT_STATED, [])
        return WordForm(word, entries[0]["headword"], entries[0]["grammar"], entries)


def get_analyzer(session: Session) -> WordAnalyzer:
    """Make the analyzer that JG_WORD_ANALYZER names. Write it as module:name."""
    name = get_settings().word_analyzer
    try:
        module, _, attribute = name.partition(":")
        analyzer: WordAnalyzer = getattr(importlib.import_module(module), attribute)(session)
    except Exception:
        # The class is code of a developer. Any error in it must give the handled error.
        logger.warning("JG_WORD_ANALYZER=%s cannot be loaded.", name, exc_info=True)
        raise AppError(
            500,
            "analyzer_unavailable",
            f"The word analyzer is not available. Check the setting JG_WORD_ANALYZER ({name}).",
        ) from None
    return analyzer
