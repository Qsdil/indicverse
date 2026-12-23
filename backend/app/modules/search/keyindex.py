"""Keep the search keys of the public texts in memory, to find the keys that are near a user text.

The comparison of one key with 50,000 keys needs 0.1 to 0.25 seconds of processor time. This
module finds the texts that can be near the key in less than a millisecond. Each trigram has one
integer with one bit for each text. One operation on such integers works on all the texts.

The index only selects texts. The caller reads each selected text again from the public rows of
the database, so an old index cannot show a text that is not public.
"""

import math
import re
import threading
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from itertools import compress
from typing import Any, NamedTuple

from rapidfuzz import process
from rapidfuzz.distance import LCSseq
from sqlalchemy import Select, Text, cast, func, literal, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.modules.bin.models import BinItem
from app.modules.releases.models import Release
from app.modules.releases.service import public_passages, public_translations
from app.modules.texts.models import Passage

# The comparison with each key of a smaller table is fast.
FULL_SEARCH_ROWS = 5000
# A shorter key with some wrong letters possibly has no equal trigram. Compare it with each key.
SHORT_KEY = 20
# The program looks for this number of adjacent equal letters, or more.
COMMON_LETTERS = 6
_CONSONANT = re.compile("[क-ह]")
_NO_VOWEL = re.compile("\u094d")
_VOWEL = re.compile("[ऄ-औ]")
# The key has one value for some of the nasals, and the last nasal of a line can be different.
# The key has no visarga and no avagraha, but the letters of a text have them.
_PLAIN = str.maketrans({**dict.fromkeys("mnNYR", "M"), **dict.fromkeys("H'\ufffd")})


# The characters "0" and "1" become the numbers 0 and 1.
_BIT = bytes.maketrans(b"01", b"\x00\x01")


class KeyRow(NamedTuple):
    id: uuid.UUID
    key: str
    # The value that gives the sequence of two texts with the same similarity.
    place: Any
    # For a verse, the result of shortest_line.
    line: int


def shortest_line(padas: Sequence[str]) -> int:
    """Give a number of letters that each line of the verse has in its key. Do not parse it.

    A consonant has a vowel after it, or a virama. The last letter of a line can be different.
    """
    return min(
        2 * len(_CONSONANT.findall(pada))
        - len(_NO_VOWEL.findall(pada))
        + len(_VOWEL.findall(pada))
        - 1
        for pada in padas
    )


def fewest_equal(size: int, lowest: float) -> int:
    """Give the smallest number of equal letters, in sequence, for this similarity to a key.

    The similarity is 2 * equal / (size + letters of the text), and equal <= letters of the text.
    """
    ratio = lowest / 100
    return math.ceil(size * ratio / (2 - ratio) - 1e-9)


def _chosen[T](items: Iterable[T], bits: int) -> list[T]:
    """Give the items whose bit is 1. The first item has the lowest bit."""
    return list(compress(items, bin(bits)[:1:-1].encode().translate(_BIT)))


def _with_bits[K](
    old: dict[K, int], places: Mapping[K, Iterable[int]], first: int, count: int
) -> dict[K, int]:
    """Add the bits of the new texts. The places start at the first new text."""
    out = dict(old)
    for key, numbers in places.items():
        part = bytearray(count // 8 + 1)
        for number in numbers:
            part[number >> 3] |= 1 << (number & 7)
        out[key] = out.get(key, 0) | int.from_bytes(part, "little") << first
    return out


@dataclass(frozen=True)
class KeyIndex:
    """The public keys of one column. An index never changes: changed() makes a new one."""

    # The index of the verses joins the letters of _PLAIN.
    is_verse: bool = False
    # A row that is not public any more keeps its place, but it has no bit in public.
    rows: list[KeyRow] = field(default_factory=list)
    trigrams: dict[str, int] = field(default_factory=dict)
    # The verses with each value of shortest_line.
    lines: dict[int, int] = field(default_factory=dict)
    # All the letters of the keys.
    letters: frozenset[str] = frozenset()
    public: int = 0
    longest: int = 0

    @property
    def is_large(self) -> bool:
        return self.public.bit_count() > FULL_SEARCH_ROWS

    def _trigrams(self, key: str) -> list[str]:
        if self.is_verse:
            key = key.translate(_PLAIN)
        return [key[i : i + 3] for i in range(len(key) - 2)]

    def changed(self, added: Sequence[KeyRow], gone: Collection[uuid.UUID]) -> "KeyIndex":
        """Give an index with the new rows and without the rows that are not public any more."""
        first = len(self.rows)
        trigrams: dict[str, list[int]] = defaultdict(list)
        lines: dict[int, list[int]] = defaultdict(list)
        for number, row in enumerate(added):
            lines[max(COMMON_LETTERS, row.line)].append(number)
            for gram in set(self._trigrams(row.key)):
                trigrams[gram].append(number)
        public = self.public | ((1 << len(added)) - 1) << first
        for place, row in enumerate(self.rows if gone else ()):
            if row.id in gone:
                public &= ~(1 << place)
        return KeyIndex(
            self.is_verse,
            [*self.rows, *added],
            _with_bits(self.trigrams, trigrams, first, len(added)),
            _with_bits(self.lines, lines, first, len(added)),
            self.letters.union(*(row.key for row in added)),
            public,
            max([self.longest, *(len(row.key) for row in added)]),
        )

    @cached_property
    def public_rows(self) -> list[KeyRow]:
        return _chosen(self.rows, self.public)

    def containing(self, key: str) -> list[KeyRow]:
        """Give the texts that contain the key."""
        found = self.public
        for gram in self._trigrams(key):
            found &= self.trigrams.get(gram, 0)
        return [row for row in _chosen(self.rows, found) if key in row.key]

    def near(self, key: str, lowest: float) -> list[KeyRow]:
        """Give the texts that can have this similarity to the key, or more."""
        if not self.is_large:
            return self.public_rows
        # A text with the similarity has this number of the letters of the key, or more.
        fewest = fewest_equal(len(key), lowest)
        if fewest > self.longest or sum(letter in self.letters for letter in key) < fewest:
            return []
        if len(key) <= SHORT_KEY:
            return self.public_rows
        # The equal trigrams are not a safe limit: exchanged letters can break all of them. The
        # letters in sequence are safe, because the score needs this number of them.
        rows = self.public_rows
        same = process.extract(
            key,
            [row.key for row in rows],
            scorer=LCSseq.similarity,
            score_cutoff=fewest,
            limit=None,
        )
        return [rows[number] for _, _, number in same]

    def with_line(self, letters: str) -> list[KeyRow]:
        """Give the verses that can have a full line in the letters of a text."""
        runs = sets = [self.trigrams.get(gram, 0) for gram in self._trigrams(letters)]
        found = 0
        # runs[n] has the verses with each of the trigrams from n to n + step.
        for step in range(max(self.lines, default=0) - 2):
            if step:
                runs = [run and run & bits for run, bits in zip(runs, sets[step:], strict=False)]
            if not any(runs):
                break
            if step + 3 in self.lines:
                for run in runs:
                    found |= run and run & self.lines[step + 3]
        return _chosen(self.rows, found & self.public)


_lock = threading.Lock()
# For each column: the mark of the valid releases, and the index of their texts.
_indexes: dict[str, tuple[str | None, KeyIndex]] = {}


def public_keys(session: Session, column: InstrumentedAttribute[str]) -> KeyIndex:
    """Give the index of Passage.key_slp1 or Translation.key_norm.

    A text becomes public, or stops to be public, only with a change of the valid releases or of
    the bin. Each call reads their mark, so each process sees a release after its commit.
    """
    name, model = str(column), column.class_
    releases = select(cast(Release.id, Text).label("id")).where(Release.valid.is_(True))
    deletes = select(cast(BinItem.id, Text)).where(BinItem.restored_at.is_(None))
    each = releases.union_all(deletes).subquery().c.id
    mark = session.execute(
        select(func.md5(func.string_agg(each, aggregate_order_by(literal("", Text), each))))
    ).scalar_one()
    # The other threads wait. If each one reads the keys, the first requests are slow.
    with _lock:
        known, index = _indexes.get(name, ("", KeyIndex(is_verse=model is Passage)))
        if known == mark:
            return index
        base = public_passages(session) if model is Passage else public_translations(session)
        now = set(session.execute(base.with_only_columns(model.id)).scalars())
        before = {row.id for row in index.public_rows}
        more = [Passage.ref, Passage.padas] if model is Passage else [model.id]
        query: Select[Any] = base.with_only_columns(model.id, column, *more)
        if before:
            query = query.where(model.id.in_(now - before))
        new: Sequence[Any] = session.execute(query).all()
        rows = [
            KeyRow(row[0], row[1], row[2], shortest_line(row[3]) if len(row) > 3 else 0)
            for row in new
        ]
        index = index.changed(rows, before - now)
        _indexes[name] = (mark, index)
        return index
