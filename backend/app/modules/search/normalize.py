import re
import unicodedata
from typing import Literal

from indic_transliteration import sanscript

Script = Literal["devanagari", "iast", "latin"]

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_IAST_LETTERS = set("āīūṛṝḷḹṅñṭḍṇśṣḥṃ" + "āīūṛṝḷḹṅñṭḍṇśṣḥṃ".upper())
_NOT_DEVANAGARI = re.compile(r"[^ऀ-ॿ\s]")
_DROPPED = set("।॥ऽ'")
# "L" and "|" are the Vedic "ळ" and "ळ्ह".
_SLP1_LETTERS = set("aAiIuUfFxXeEoOMH~kKgGNcCjJYwWqQRtTdDnpPbBmyrlvSzshL|")
_NASALS = "NYRnm"
_CONSONANTS = "kKgGNcCjJYwWqQRtTdDnpPbBmyrlvSzsh"
_NASAL_BEFORE_CONSONANT = re.compile(f"[{_NASALS}](?= ?[{_CONSONANTS}])")
_CAPITAL_IN_WORD = re.compile(r"[a-z][A-Z]")
_DOT_ABOVE_M = str.maketrans("ṁṀ", "ṃṂ")


def detect_script(text: str) -> Script:
    """Return the script of the text. Devanagari wins over IAST, and IAST over latin."""
    # A PDF or macOS can give a letter and its mark as two characters (NFD).
    text = unicodedata.normalize("NFC", text).translate(_DOT_ABOVE_M)
    if _DEVANAGARI.search(text):
        return "devanagari"
    if any(char in _IAST_LETTERS for char in text):
        return "iast"
    return "latin"


def _remove_marks(text: str) -> str:
    """Remove digits, danda, avagraha, apostrophe, and punctuation. Keep spaces."""
    kept = []
    for char in text:
        category = unicodedata.category(char)
        if char in _DROPPED or category == "Nd" or category[0] in "PS":
            continue
        kept.append(char)
    return "".join(kept)


def _is_own_letter(char: str, script: Script) -> bool:
    if script == "devanagari":
        return _DEVANAGARI.match(char) is not None
    # A mark or a modifier belongs to the letter before it.
    return unicodedata.name(char, "?").split()[0] in ("LATIN", "COMBINING", "MODIFIER")


def compared_part(text: str) -> str | None:
    """Give the words that to_key uses, if the text has also letters of a different script.

    Return None if to_key uses all the letters.
    """
    script = detect_script(_remove_marks(text))
    own = "".join(
        " " if unicodedata.category(char)[0] in "LM" and not _is_own_letter(char, script) else char
        for char in text
    )
    if own == text:
        return None
    return " ".join(word for word in own.split() if any(map(str.isalpha, word)))


def to_key(s: str) -> str:
    """Make the SLP1 match key of a Sanskrit text. It is the same for all three scripts."""
    text = unicodedata.normalize("NFC", s).translate(_DOT_ABOVE_M)
    # Joiners (ZWJ, ZWNJ) and other format characters do not split a word.
    text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    text = _remove_marks(text)
    script = detect_script(text)
    if script == "devanagari":
        # Mixed input: only the Devanagari runs go in the key.
        text = _NOT_DEVANAGARI.sub(" ", text)
        text = sanscript.transliterate(text, sanscript.DEVANAGARI, sanscript.SLP1)
    elif script == "iast":
        # The case of IAST has no meaning. The library does not know "Ṃ" and "Ḥ".
        text = sanscript.transliterate(text.lower(), sanscript.IAST, sanscript.SLP1)
    else:
        # HK is case-sensitive. Keep the case only for HK capitals inside a word.
        if not _CAPITAL_IN_WORD.search(text):
            text = text.lower()
        text = sanscript.transliterate(text, sanscript.HK, sanscript.SLP1)
    words = []
    for word in text.split():
        word = "".join(char for char in word if char in _SLP1_LETTERS)
        if word.endswith("m"):
            word = word[:-1] + "M"
        words.append(word)
    # The nasal rule looks across one space, so word splits do not change the key.
    key = _NASAL_BEFORE_CONSONANT.sub("M", " ".join(words))
    return key.replace("H", "").replace(" ", "")


def text_key(s: str) -> str:
    """Make the match key of an English or Hindi text.

    The marks of the Latin letters are removed, so "café" and "cafe" have one key. The same rule
    removes a mark of each script that is not Devanagari. The texts of the project are English and
    Hindi, so this has no effect now. A translation in a different Indic script needs its own rule.
    """
    out = []
    for char in unicodedata.normalize("NFC", s).lower():
        if _DEVANAGARI.match(char):
            # Keep letters, digits, and vowel signs. A danda becomes a space.
            out.append(char if unicodedata.category(char)[0] in "LNM" else " ")
            continue
        for part in unicodedata.normalize("NFD", char):
            category = unicodedata.category(part)
            if category == "Mn":
                continue
            if category[0] in "LN":
                out.append(part)
            else:
                out.append(" ")
    return " ".join(unicodedata.normalize("NFC", "".join(out)).split())
