"""Make a Bhagavad Gita file from Wikisource. Development only. The script needs the internet.

Run: uv run python seed/fetch_sample.py sample   (chapters 2 and 12, gita_sample.json)
     uv run python seed/fetch_sample.py full     (all 18 chapters, gita_full.json)

The script stops at a verse that it cannot parse. It never invents or repairs text. It corrects
only the verse numbers in MISPRINTS.
"""

import json
import re
import sys
import time
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

import httpx

SEED = Path(__file__).resolve().parent
USER_AGENT = "gita-sample-fetcher/1.0"
TRANSLATOR = "Annie Besant"
LICENCE_NOTE = (
    "Sanskrit: the Bhagavad Gita is an ancient work in the public domain. The text is the "
    "transcription on Sanskrit Wikisource, which does not name its printed edition. "
    "English: Annie Besant, The Bhagavad-Gita, 4th edition, G. A. Natesan, Madras, 1922, from "
    "English Wikisource. It is in the public domain in the United States (published before "
    "1931) and in countries with a term of life plus 70 years or less (Besant died in 1933). "
    "Wikisource site text has the licence CC BY-SA 4.0."
)
FULL_NOTE = (
    " In chapter 13, Besant counts the question of Arjuna as verse 1. The Sanskrit page does not "
    "have this verse, so the file does not have it, and her verse 2 is BG 13.1 here."
)
# Chapter: (Sanskrit page, number of verses)
CHAPTERS = {
    1: ("अर्जुनविषादयोगः", 47),
    2: ("साङ्ख्ययोगः", 72),
    3: ("कर्मयोगः", 43),
    4: ("ज्ञानकर्मसंन्यासयोगः", 42),
    5: ("कर्मसंन्यासयोगः", 29),
    6: ("आत्मसंयमयोगः", 47),
    7: ("ज्ञानविज्ञानयोगः", 30),
    8: ("अक्षरब्रह्मयोगः", 28),
    9: ("राजविद्याराजगुह्ययोगः", 34),
    10: ("विभूतियोगः", 42),
    11: ("विश्वरूपदर्शनयोगः", 55),
    12: ("भक्तियोगः", 20),
    13: ("क्षेत्रक्षेत्रज्ञविभागयोगः", 34),
    14: ("गुणत्रयविभागयोगः", 27),
    15: ("पुरुषोत्तमयोगः", 20),
    16: ("दैवासुरसम्पद्विभागयोगः", 24),
    17: ("श्रद्धात्रयविभागयोगः", 28),
    18: ("मोक्षसंन्यासयोगः", 78),
}
# Name: (chapters, file, label, edition code, end of the licence note)
EDITIONS = {
    "sample": ((2, 12), "gita_sample.json", "sample", "BG-SAMPLE", ""),
    "full": (tuple(CHAPTERS), "gita_full.json", "full", "BG-BESANT-1922", FULL_NOTE),
}
# (Chapter, verse): the wrong number in the English page. An empty text is a missing number.
MISPRINTS = {(10, 31): "", (11, 8): "", (17, 19): "20", (18, 14): "15"}

_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_POEM = re.compile(r"<poem>(.*?)</poem>", re.DOTALL)
_VERSE_END = re.compile(r"॥\s*([०-९]+)\s*-\s*([०-९]+)\s*॥$")
# The source has a hyphen at some pada breaks, for example in BG 2.6.
# The zero-width joiners tell only how to draw a letter group.
_VERSE_LINE = re.compile(r"[\u0900-\u097F\u200C\u200D -]+")
_SPEAKER = re.compile(r"[\u0900-\u097F]+( उ|नु)वाच")
_OPENING = re.compile(r"ॐ|श्रीपरमात्मने नमः|अथ श्रीमद्भगवद्गीता|(अथ )?\S+ऽध्यायः")
_DISCOURSE_TITLE = re.compile(
    r"((ॐ )?Aum\. THE BHAGAVAD-GITA THE LORD'S SONG\. )?[A-Z]+ DISCOURSE\."
)
# One bracket is missing at some verses, for example BG 6.23 and BG 18.32.
_VERSE_NUMBER = re.compile(r"\((\d+)\)?|(\d+)\)")
_COLOPHON = "Thus in the glorious Upanishads of the Bhagavad-Gita"
_VOID_TAGS = {"br", "hr", "img", "link", "meta", "wbr"}
_SKIPPED_CLASSES = {"reference", "pagenum", "ws-noexport"}


class ParseError(Exception):
    """The source text does not have the expected form."""


def _add_verse(verses: dict, chapter: int, number: int, value) -> None:
    expected = len(verses) + 1
    if number != expected:
        raise ParseError(f"BG {chapter}.{expected}: the source has the number {number}.")
    verses[number] = value


def parse_sanskrit(wikitext: str, chapter: int) -> dict[int, list[str]]:
    """Read each verse as its source lines. A speaker line stays as the first line."""
    verses: dict[int, list[str]] = {}
    for poem in _POEM.findall(wikitext):
        lines = [line.replace("'''", "").strip() for line in poem.splitlines()]
        lines = [line for line in lines if line and not _OPENING.fullmatch(line)]
        end = _VERSE_END.search(lines[-1]) if lines else None
        if end is None:
            continue  # The colophon of the chapter. A lost verse gives a gap in the numbers.
        ref = f"BG {chapter}.{len(verses) + 1}"
        if int(end[1].translate(_DIGITS)) != chapter:
            raise ParseError(f"{ref}: the source has the chapter {end[1]}.")
        lines[-1] = _VERSE_END.sub("॥", lines[-1])
        body = [line for line in lines if not _SPEAKER.fullmatch(line)]
        if (
            len(body) not in (2, 4)
            or not body[len(body) // 2 - 1].endswith("।")
            or not all(_VERSE_LINE.fullmatch(line) for line in body)
        ):
            raise ParseError(f"{ref}: unknown lines {lines}.")
        _add_verse(verses, chapter, int(end[2].translate(_DIGITS)), lines)
    return verses


class _EnglishParser(HTMLParser):
    """Collect the English text between a Sanskrit block and its verse number."""

    def __init__(self, chapter: int):
        super().__init__()
        self.chapter = chapter
        self.verses: dict[int, str] = {}
        self.text: list[str] = []
        self.open_tags: list[str] = []  # one role for each open tag

    def handle_starttag(self, tag, attrs):
        if tag in _VOID_TAGS:
            return
        values = dict(attrs)
        classes = set((values.get("class") or "").split())
        role = ""
        if "prp-pages-output" in classes:
            role = "pages"
        elif tag == "style" or classes & _SKIPPED_CLASSES:
            role = "skip"
        elif values.get("lang") == "sa":
            role = "sanskrit"
            if tag == "div" and "pages" in self.open_tags:
                self._start_verse()
        elif "wst-floatright" in classes:
            role = "number"
        self.open_tags.append(role)

    def handle_endtag(self, tag):
        if tag not in _VOID_TAGS:
            self.open_tags.pop()

    def handle_data(self, data):
        if "pages" not in self.open_tags or "skip" in self.open_tags:
            return
        if "sanskrit" in self.open_tags:
            if re.search("[A-Za-z]", data):
                raise ParseError(f"{self._ref()}: Latin letters in a Sanskrit part: {data!r}.")
            return
        if "number" not in self.open_tags:
            self.text.append(data)
            return
        number = _VERSE_NUMBER.fullmatch(data.strip())
        text = self._take_text()
        if number is None or not text:
            raise ParseError(f"{self._ref()}: no text or a wrong number {data!r}.")
        printed = number[1] or number[2]
        value = int(printed)
        if self._misprint() == printed:
            value = len(self.verses) + 1
        _add_verse(self.verses, self.chapter, value, text)

    def _misprint(self) -> str | None:
        return MISPRINTS.get((self.chapter, len(self.verses) + 1))

    def _ref(self) -> str:
        return f"BG {self.chapter}.{len(self.verses) + 1}"

    def _take_text(self) -> str:
        text = " ".join("".join(self.text).split())
        self.text = []
        return text

    def _start_verse(self) -> None:
        text = self._take_text()
        if text and self._misprint() == "":
            self.verses[len(self.verses) + 1] = text
        elif (
            text
            and not text.startswith(_COLOPHON)
            and not (_DISCOURSE_TITLE.fullmatch(text) and not self.verses)
        ):
            raise ParseError(f"{self._ref()}: text with no verse number: {text!r}.")


def parse_english(html: str, chapter: int) -> dict[int, str]:
    """Read each verse as the English text before its number, with no footnote marks."""
    parser = _EnglishParser(chapter)
    parser.feed(html)
    parser.close()
    return parser.verses


def use_sanskrit_numbers(chapter: int, english: dict[int, str]) -> dict[int, str]:
    """Give the English verses the numbers of the Sanskrit page. Only chapter 13 is different."""
    if chapter != 13:
        return english
    return {number - 1: text for number, text in english.items() if number > 1}


def check_count(chapter: int, sanskrit: set[int], english: set[int], count: int) -> None:
    """Stop at the first verse that is missing from a source or is over the known count."""
    expected = set(range(1, count + 1))
    wrong = (expected ^ sanskrit) | (expected ^ english)
    if wrong:
        raise ParseError(
            f"BG {chapter}.{min(wrong)}: the sources do not agree. Sanskrit has "
            f"{len(sanskrit)} verses, English has {len(english)}, and {count} are expected."
        )


def _fetch(client: httpx.Client, site: str, page: str, prop: str) -> tuple[str, str]:
    """Return the page content and the permanent URL of its revision."""
    params = {
        "action": "parse",
        "page": page,
        "prop": f"{prop}|revid",
        "format": "json",
        "formatversion": "2",
    }
    for _ in range(5):
        response = client.get(f"https://{site}/w/api.php", params=params)
        if response.status_code != 429:
            break
        time.sleep(60)  # The site limits the number of requests.
    response.raise_for_status()
    parsed = response.json()["parse"]
    return parsed[prop], f"https://{site}/w/index.php?oldid={parsed['revid']}"


def main(name: str) -> None:
    chapters, file_name, label, edition_code, note = EDITIONS[name]
    passages, translations, urls = [], [], []
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=60) as client:
        for chapter in chapters:
            sanskrit_page, count = CHAPTERS[chapter]
            sanskrit_page = f"भगवद्गीता/{sanskrit_page}"
            english_page = f"Bhagavad-Gita (Besant 4th)/Discourse {chapter}"
            wikitext, sanskrit_url = _fetch(client, "sa.wikisource.org", sanskrit_page, "wikitext")
            html, english_url = _fetch(client, "en.wikisource.org", english_page, "text")
            urls += [sanskrit_url, english_url]
            sanskrit = parse_sanskrit(wikitext, chapter)
            english = use_sanskrit_numbers(chapter, parse_english(html, chapter))
            check_count(chapter, set(sanskrit), set(english), count)
            for verse, padas in sanskrit.items():
                ref = f"BG {chapter}.{verse}"
                passages.append({"ref": ref, "chapter": chapter, "verse": verse, "padas": padas})
                translations.append(
                    {
                        "ref": ref,
                        "language": "en",
                        "translator": TRANSLATOR,
                        "text": english[verse],
                    }
                )
    data = {
        "label": label,
        "source_url": urls,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "licence_note": LICENCE_NOTE + note,
        "edition_code": edition_code,
        "area": "gita_yoga",
        "passages": passages,
        "translations": translations,
    }
    output = SEED / file_name
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(passages)} passages and {len(translations)} translations to {output}.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in EDITIONS:
        sys.exit(f"Usage: fetch_sample.py {'|'.join(EDITIONS)}")
    main(sys.argv[1])
