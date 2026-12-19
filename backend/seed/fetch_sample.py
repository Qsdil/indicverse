"""Make gita_sample.json from Wikisource. Development only. The script needs the internet.

Run: uv run python seed/fetch_sample.py

The script takes Bhagavad Gita chapters 2 and 12. It stops at a verse that it cannot
parse. It never invents or repairs text.
"""

import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

import httpx

OUTPUT = Path(__file__).resolve().parent / "gita_sample.json"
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
# Chapter: (Sanskrit page, English page, number of verses)
CHAPTERS = {
    2: ("भगवद्गीता/साङ्ख्ययोगः", "Bhagavad-Gita (Besant 4th)/Discourse 2", 72),
    12: ("भगवद्गीता/भक्तियोगः", "Bhagavad-Gita (Besant 4th)/Discourse 12", 20),
}

_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_POEM = re.compile(r"<poem>(.*?)</poem>", re.DOTALL)
_VERSE_END = re.compile(r"॥\s*([०-९]+)\s*-\s*([०-९]+)\s*॥$")
# The source has a hyphen at some pada breaks, for example in BG 2.6.
_VERSE_LINE = re.compile(r"[\u0900-\u097F -]+")
_SPEAKER = re.compile(r"[\u0900-\u097F]+( उ|नु)वाच")
_OPENING = re.compile(r"ॐ|श्रीपरमात्मने नमः|अथ \S+ऽध्यायः")
_DISCOURSE_TITLE = re.compile(r"[A-Z]+ DISCOURSE\.")
_VERSE_NUMBER = re.compile(r"\((\d+)\)")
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
        speaker = lines[:1] if _SPEAKER.fullmatch(lines[0]) else []
        body = lines[len(speaker) :]
        if (
            len(body) != 2
            or not body[0].endswith("।")
            or not all(_VERSE_LINE.fullmatch(line) for line in body)
        ):
            raise ParseError(f"{ref}: unknown lines {lines}.")
        _add_verse(verses, chapter, int(end[2].translate(_DIGITS)), speaker + body)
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
        elif tag == "div" and values.get("lang") == "sa":
            role = "skip"
            if "pages" in self.open_tags:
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
        if "number" not in self.open_tags:
            self.text.append(data)
            return
        number = _VERSE_NUMBER.fullmatch(data.strip())
        text = self._take_text()
        if number is None or not text:
            raise ParseError(f"{self._ref()}: no text or a wrong number {data!r}.")
        _add_verse(self.verses, self.chapter, int(number[1]), text)

    def _ref(self) -> str:
        return f"BG {self.chapter}.{len(self.verses) + 1}"

    def _take_text(self) -> str:
        text = " ".join("".join(self.text).split())
        self.text = []
        return text

    def _start_verse(self) -> None:
        text = self._take_text()
        if text and not (_DISCOURSE_TITLE.fullmatch(text) and not self.verses):
            raise ParseError(f"{self._ref()}: text with no verse number: {text!r}.")


def parse_english(html: str, chapter: int) -> dict[int, str]:
    """Read each verse as the English text before its number, with no footnote marks."""
    parser = _EnglishParser(chapter)
    parser.feed(html)
    parser.close()
    return parser.verses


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
    response = client.get(
        f"https://{site}/w/api.php",
        params={
            "action": "parse",
            "page": page,
            "prop": f"{prop}|revid",
            "format": "json",
            "formatversion": "2",
        },
    )
    response.raise_for_status()
    parsed = response.json()["parse"]
    return parsed[prop], f"https://{site}/w/index.php?oldid={parsed['revid']}"


def main() -> None:
    passages, translations, urls = [], [], []
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=60) as client:
        for chapter, (sanskrit_page, english_page, count) in CHAPTERS.items():
            wikitext, sanskrit_url = _fetch(client, "sa.wikisource.org", sanskrit_page, "wikitext")
            html, english_url = _fetch(client, "en.wikisource.org", english_page, "text")
            urls += [sanskrit_url, english_url]
            sanskrit = parse_sanskrit(wikitext, chapter)
            english = parse_english(html, chapter)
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
        "label": "sample",
        "source_url": urls,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "licence_note": LICENCE_NOTE,
        "edition_code": "BG-SAMPLE",
        "area": "gita_yoga",
        "passages": passages,
        "translations": translations,
    }
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(passages)} passages and {len(translations)} translations to {OUTPUT}.")


if __name__ == "__main__":
    main()
