from dataclasses import dataclass
from difflib import Match, SequenceMatcher

from app.modules.search.letters import Letters, find_part, parse_letters, user_readings

# A block of this many equal letters is good evidence, also far from the other blocks.
LONG_BLOCK = 4


@dataclass(frozen=True)
class Token:
    text: str
    same: bool


@dataclass(frozen=True)
class ComparisonRow:
    pada_index: int
    stored: list[Token]
    user: list[Token]


class _Side:
    """The letters of one text, and the words that are different."""

    def __init__(self, letters: Letters) -> None:
        self.letters = letters
        self.word_of = letters.word_of
        self.different: set[int] = set()

    def mark(self, start: int, end: int) -> None:
        self.different.update(self.word_of[start:end])

    def same_word(self, first: int, second: int) -> bool:
        return self.word_of[first] == self.word_of[second]


def _is_near(block: Match, anchor: Match) -> bool:
    """Tell if a block continues the anchor block. A short block far away is an accident."""
    shift = abs((block.b - anchor.b) - (block.a - anchor.a))
    return block.size >= LONG_BLOCK or shift <= block.size


def _equal_blocks(user: _Side, stored: _Side) -> list[Match]:
    """Find the equal letters, from the longest block to the two ends."""
    matcher = SequenceMatcher(None, user.letters.base, stored.letters.base, autojunk=False)
    blocks = matcher.get_matching_blocks()[:-1]
    if not blocks:
        return []
    longest = max(range(len(blocks)), key=lambda index: blocks[index].size)
    kept = [blocks[longest]]
    for block in blocks[longest + 1 :]:
        if _is_near(block, kept[-1]):
            kept.append(block)
    for block in reversed(blocks[:longest]):
        if _is_near(block, kept[0]):
            kept.insert(0, block)
    return kept


def _mark_differences(user: _Side, stored: _Side, blocks: list[Match]) -> None:
    """Mark each word with a letter that is not equal.

    The stored words before the first block and after the last block are not errors: the user
    possibly gave only a part of the verse. If a word has a different letter, the word on the
    other side at the same place is also different.
    """
    user_size = len(user.word_of)
    if not blocks:
        user.mark(0, user_size)
        stored.mark(0, len(stored.word_of))
        return
    first, last = blocks[0], blocks[-1]
    end_a, end_b = last.a + last.size, last.b + last.size
    user.mark(0, first.a)
    user.mark(end_a, user_size)
    if first.a and user.same_word(first.a - 1, first.a):
        stored.mark(first.b, first.b + 1)
    if end_a < user_size and user.same_word(end_a - 1, end_a):
        stored.mark(end_b - 1, end_b)

    # The quote must start and end at a word limit of the stored text (Ruling R39).
    if not stored.letters.starts_word(first.b):
        user.mark(first.a, first.a + 1)
        stored.mark(first.b, first.b + 1)
    if not stored.letters.ends_word(end_b - 1):
        user.mark(end_a - 1, end_a)
        stored.mark(end_b - 1, end_b)

    # A nasal can have the same base, but be a different letter.
    for block in blocks:
        for a, b in zip(
            range(block.a, block.a + block.size),
            range(block.b, block.b + block.size),
            strict=True,
        ):
            if not user.letters.options[a] & stored.letters.options[b]:
                user.mark(a, a + 1)
                stored.mark(b, b + 1)

    for left, right in zip(blocks, blocks[1:], strict=False):
        a1, a2 = left.a + left.size, right.a
        b1, b2 = left.b + left.size, right.b
        user.mark(a1, a2)
        stored.mark(b1, b2)
        if b1 < b2:
            if stored.same_word(b1 - 1, b1):
                user.mark(a1 - 1, a1)
            if stored.same_word(b2 - 1, b2):
                user.mark(a2, a2 + 1)
        if a1 < a2:
            if user.same_word(a1 - 1, a1):
                stored.mark(b1 - 1, b1)
            if user.same_word(a2 - 1, a2):
                stored.mark(b2, b2 + 1)


def _best_reading(user_text: str, stored: Letters) -> tuple[Letters, list[Match]]:
    """Give the reading that is fully in the stored text, with its block. Else the first one."""
    readings = user_readings(user_text)
    for reading in readings:
        start = find_part(reading, stored)
        if start is not None:
            return reading, [Match(0, start, len(reading.base))]
    return readings[0], []


def compare_rows(user_text: str, padas: list[str]) -> list[ComparisonRow]:
    """Compare the letters of the user text with the letters of the stored padas.

    Spaces, punctuation, numbers, and the script are never a difference. The letters control
    the alignment, so the user can put the spaces in other places. If the user text is fully
    in the stored text, no word is different.

    Known limit: a user word that covers two padas shows in the row of its first letter.
    """
    rows = [ComparisonRow(pada_index=i, stored=[], user=[]) for i in range(len(padas))]
    if not rows:
        return rows
    pada_of = [index for index, pada in enumerate(padas) for _ in pada.split()]
    stored = _Side(parse_letters(" ".join(padas)))
    reading, blocks = _best_reading(user_text, stored.letters)
    user = _Side(reading)
    blocks = blocks or _equal_blocks(user, stored)
    _mark_differences(user, stored, blocks)

    user_row: dict[int, int] = {}
    for block in blocks:
        for offset in range(block.size):
            number = user.word_of[block.a + offset]
            user_row.setdefault(number, pada_of[stored.word_of[block.b + offset]])

    for index, word in enumerate(stored.letters.words):
        token = Token(text=word, same=index not in stored.different)
        rows[pada_of[index]].stored.append(token)
    # A user token with no equal letter goes to the row of the previous token.
    row = 0
    for index, word in enumerate(user_text.split()):
        row = user_row.get(index, row)
        rows[row].user.append(Token(text=word, same=index not in user.different))
    return rows
