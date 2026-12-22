import unicodedata
from typing import Literal

TextClass = Literal["ok", "legacy_font", "damaged", "empty"]

# The fonts of this list show Latin letters as Devanagari. Their text layer is not the real text.
LEGACY_FONTS = ("kruti", "devlys", "chanakya", "shusha", "walkman", "aps-dv", "shivaji")
MAX_BAD_PART = 0.05
MIN_LETTERS = 20


def _is_bad(char: str) -> bool:
    return char == "\ufffd" or (char not in "\t\n\r" and unicodedata.category(char) in ("Cc", "Co"))


def classify_text_layer(text: str, font_names: list[str]) -> TextClass:
    """Tell if the text layer of a page can be used as text."""
    names = [name.lower() for name in font_names]
    if any(legacy in name for legacy in LEGACY_FONTS for name in names):
        return "legacy_font"
    if sum(map(_is_bad, text)) > MAX_BAD_PART * len(text):
        return "damaged"
    if sum(unicodedata.category(char).startswith("L") for char in text) < MIN_LETTERS:
        return "empty"
    return "ok"
