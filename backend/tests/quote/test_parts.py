"""Pastes with more than one verse, or with other words (Rulings R40, R43, and R44)."""

import json
import re
import time
import unicodedata

import pytest
from indic_transliteration import sanscript
from sqlalchemy import event, update

from app.modules.quote import parts
from app.modules.quote.parts import MAX_PARTS, split
from app.modules.quote.service import check_quote
from app.modules.search.embed import EmbedError, FakeEmbedder
from app.modules.search.letters import parse_letters
from app.modules.texts.models import Passage
from tests.quote.conftest import SAMPLE

DATA = json.loads(SAMPLE.read_text(encoding="utf-8"))
PADAS = {p["ref"]: p["padas"] for p in DATA["passages"]}
ENGLISH = {t["ref"]: t["text"] for t in DATA["translations"]}
V47, V48, V49 = (" ".join(PADAS[f"BG 2.{n}"]) for n in (47, 48, 49))
HALF_47 = "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन"
HALF_48 = "योगस्थः कुरु कर्माणि सङ्गं त्यक्त्वा धनंजय"


def iast(text: str) -> str:
    return sanscript.transliterate(text, sanscript.DEVANAGARI, sanscript.IAST)


def bare(text: str) -> str:
    return " ".join(text.replace("॥", "").replace("।", "").split())


def lines(ref: str, count: int = 2) -> str:
    """Write a verse on two or four lines."""
    words = bare(" ".join(PADAS[ref])).split()
    size = -(-len(words) // count)
    return "\n".join(" ".join(words[i : i + size]) for i in range(0, len(words), size))


def check(session, text, embedder=None):
    result = check_quote(session, text, embedder or FakeEmbedder())
    if result.parts:
        assert (result.results, result.input_too_short) == ([], False)
        # No letter of the input goes away.
        assert "".join("".join(p.text for p in result.parts).split()) == "".join(text.split())
    return result


def shape(result):
    return [(p.verdict, p.results[0].passage.ref if p.results else None) for p in result.parts]


TWO = [("found", "BG 2.47"), ("found", "BG 2.48")]


@pytest.mark.parametrize(
    "text",
    [
        f"{V47} {V48}",
        f"{V47}\n{V48}",
        f"{V47}\n\n{V48}",
        f"{V47} २.४७ ॥ {V48} २.४८ ॥",
        f"{V47}४७॥\n{V48}४८॥",
        f"{V47} 2.47 ॥\n\n{V48} 2.48 ॥".replace("॥", "||").replace("।", "|"),
        f"{V47} {V48}".replace("॥", "।।"),
        f"{bare(V47)} {bare(V48)}",  # no limit at all
        f"{bare(V47)}\n{bare(V48)}",
        f"{lines('BG 2.47')}\n{lines('BG 2.48')}",
        f"{lines('BG 2.47', 4)}\n{lines('BG 2.48', 4)}",
        f"{lines('BG 2.47', 4)} ॥ ४७ ॥\r\n{lines('BG 2.48', 4)} ॥ ४८ ॥",
        f"{V47} (BG 2.47) {V48} (BG 2.48)",
        f"BG 2.47\n{V47}\nBG 2.48\n{V48}",
        f"{V47}\n- Bhagavad Gita 2.47\n{V48}\n- Bhagavad Gita 2.48",
        f"BG 2.47: {V47}\nBG 2.48: {V48}",
        iast(f"{V47}\n{V48}"),
        unicodedata.normalize("NFD", iast(f"{bare(V47)} {bare(V48)}")),
        f"‘{V47}\n{V48}’",
        f"🙏 *{V47}* 🙏\n\n*{V48}* 🙏",
    ],
)
def test_two_consecutive_verses_are_found(sample, text):
    result = check(sample, text)
    assert (result.verdict, shape(result)) == ("found", TWO)
    assert all((m.is_part, m.typed_ref) == (False, None) for m in result.all_results)


def test_the_verses_do_not_have_to_be_consecutive_or_in_the_same_chapter(sample):
    result = check(sample, f"{V47}\n{lines('BG 12.13')}\n{V47}")
    assert (result.verdict, shape(result)) == (
        "found",
        [("found", "BG 2.47"), ("found", "BG 12.13"), ("found", "BG 2.47")],
    )


@pytest.mark.parametrize("separator", ["\n", "\n\n", " ॥ "])
def test_the_first_halves_of_two_verses(sample, separator):
    result = check(sample, f"{HALF_47}{separator}{HALF_48}")
    assert shape(result) == TWO
    assert all(m.is_part for m in result.all_results)
    # Two halves can look like one verse, also with a clear limit between them.
    assert result.verdict == "close_match"


@pytest.mark.parametrize("separator", ["\n\n", " ॥ ", "\n"])
def test_two_halves_of_one_verse_are_found(sample, separator):
    second = " ".join(PADAS["BG 2.47"][1:])
    assert check(sample, f"{HALF_47}{separator}{second}").verdict == "found"
    assert check(sample, f"{HALF_47}{separator}{iast(second)}").verdict == "found"
    # The first half in Sanskrit, and the remaining words in the translation of this verse.
    assert check(sample, f"{HALF_47}{separator}never {AFTER_NEVER}").verdict == "found"


def test_short_parts_give_the_result_of_the_full_text(sample):
    result = check(sample, "na\n\nमा")
    assert (result.verdict, result.parts, result.input_too_short) == ("not_found", [], True)
    # A longer part was checked, so the parts stay.
    result = check(sample, "न\n\nGood morning to all my friends")
    assert [p.input_too_short for p in result.parts] == [True, False]
    assert result.input_too_short is False


@pytest.mark.parametrize("count", [1, 2, 4])
def test_three_verses_with_one_changed_word(sample, count):
    changed = lines("BG 2.48", count).replace("सङ्गं", "रागं")
    text = f"{lines('BG 2.47', count)}\n{changed}\n{lines('BG 2.49', count)}"
    result = check(sample, text)
    assert result.verdict == "close_match"
    assert shape(result) == [
        ("found", "BG 2.47"),
        ("close_match", "BG 2.48"),
        ("found", "BG 2.49"),
    ]
    rows = result.parts[1].results[0].comparison
    assert "रागं" in [t.text for row in rows for t in row.user if not t.same]


def test_two_changed_verses_give_two_close_parts(sample):
    first = lines("BG 2.47").replace("कदाचन", "कदापि").replace("सङ्गो", "रागो")
    second = lines("BG 2.48").replace("सङ्गं", "रागं").replace("योग", "भोग")
    result = check(sample, f"{first}\n{second}\n\n{V49}")
    assert result.verdict == "close_match"
    assert shape(result) == [
        ("close_match", "BG 2.47"),
        ("close_match", "BG 2.48"),
        ("found", "BG 2.49"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        f"Good morning to all my friends\n{V47}\nHave a very nice day",
        f"Good morning to all my friends {V47} Have a very nice day",
        f"नमस्ते मित्रों आज का विचार\n\n{V47}\n\nइस पर विचार करें और आगे भेजें",
        iast(f"{bare(V47)}").join(["Good morning to all my friends ", " Have a very nice day"]),
    ],
)
def test_a_verse_with_text_before_and_after_it(sample, text):
    result = check(sample, text)
    assert result.verdict == "close_match"
    assert shape(result) == [("not_found", None), ("found", "BG 2.47"), ("not_found", None)]


def test_a_verse_with_its_translation_below_it(sample):
    result = check(sample, f"{V47}\n{ENGLISH['BG 2.47']}\n(BG 2.47)")
    assert result.verdict == "found"
    assert shape(result) == [("found", "BG 2.47"), ("found", "BG 2.47")]
    assert [p.results[0].match_kind for p in result.parts] == ["exact", "translation"]


def test_the_lines_of_two_texts_can_alternate(sample):
    second = bare(PADAS["BG 2.47"][1])
    for text in (
        f"{HALF_47}\n{iast(HALF_47)}\n{second}\n{iast(second)}",
        f"{HALF_47}\n{ENGLISH['BG 2.47']}\n{second}",
        f"{BEFORE_NEVER}\n{V47}\nnever {AFTER_NEVER}",
        f"{V47}\n{ENGLISH['BG 2.47']}\n{V48}\n{ENGLISH['BG 2.48']}",
    ):
        result = check(sample, text)
        assert (result.verdict, {p.verdict for p in result.parts}) == ("found", {"found"}), text


def test_an_emoji_is_not_a_word(sample):
    # The letters of a flag are not a word.
    result = check(sample, f"🇮🇳 {V47} 🙏™\n{V48} 🚩")
    assert (result.verdict, shape(result)) == ("found", TWO)


def test_a_verse_with_a_free_translation_below_it(sample):
    result = check(sample, f"{V47}\nYou may work, but you may not claim what the work gives")
    assert result.verdict == "close_match"
    assert shape(result)[0] == ("found", "BG 2.47")
    assert result.parts[1].verdict != "found"


def test_a_verse_with_its_transliteration(sample):
    for verse in (V47, HALF_47):
        result = check(sample, f"{verse}\n{iast(verse)}")
        assert (result.verdict, shape(result)) == ("found", [("found", "BG 2.47")] * 2)
    # The second half in IAST continues the first half. In the other sequence, it does not.
    other = iast(" ".join(V47.split()[5:-1]))
    assert check(sample, f"{HALF_47}\n{other}").verdict == "found"
    assert check(sample, f"{other}\n{HALF_47}").verdict == "close_match"
    assert check(sample, f"{FIVE[0]}\n{iast(FIVE[2])}").verdict == "close_match"


@pytest.mark.parametrize(
    ("line", "verse", "permitted"),
    [
        ("श्रीभगवानुवाच", "BG 2.47", True),  # the speaker of BG 2.11 continues
        ("श्रीभगवान् उवाच ।", "BG 2.47", True),
        ("śrī bhagavān uvāca", "BG 2.47", True),
        ("Krishna said:", "BG 2.47", True),
        ("Lord Krishna says -", "BG 2.47", True),
        ("श्री कृष्ण ने कहा:", "BG 2.47", True),
        ("Arjuna said:", "BG 2.54", True),
        ("अर्जुन उवाच", "BG 2.47", False),
        ("सञ्जय उवाच", "BG 2.47", False),
        ("Arjuna said:", "BG 2.47", False),
        ("Krishna said:", "BG 2.54", False),
        ("Krishna said:", "BG 2.5", False),  # Arjuna speaks from BG 2.4
        ("Krishna never said:", "BG 2.47", False),
        ("Krishna said: not", "BG 2.47", False),
        ("न श्रीभगवानुवाच", "BG 2.47", False),
        ("Gandhi said:", "BG 2.47", False),
    ],
)
@pytest.mark.parametrize("limit", ["\n", " ", "\n\n"])
def test_a_speaker_line(sample, line, verse, permitted, limit):
    padas = [p for p in PADAS[verse] if not p.endswith("वाच")]
    result = check(sample, line + limit + "\n".join(padas))
    assert (result.parts[-1].verdict, result.parts[-1].results[0].passage.ref) == ("found", verse)
    assert result.verdict == ("found" if permitted else "close_match")
    if permitted:
        assert (result.parts[0].verdict, result.parts[0].results) == ("found", [])
        assert len(result.parts) == 2
    else:
        assert result.parts[0].verdict == "not_found"


def test_a_stored_speaker_line_is_a_part_of_its_verse(sample):
    result = check(sample, f"{V47}\n\n" + "\n".join(PADAS["BG 2.55"]))
    assert (result.verdict, shape(result)) == ("found", [TWO[0], ("found", "BG 2.55")])


def test_a_speaker_line_needs_a_verse_after_it(sample):
    assert check(sample, f"{V47}\nश्रीभगवानुवाच").verdict == "close_match"
    assert check(sample, f"{V47}\nKrishna said:\nBe the change").verdict == "close_match"


def test_a_missing_verse_hides_the_speaker(sample):
    # If BG 2.30 is not public, the speaker of BG 2.47 is not sure.
    nested = sample.begin_nested()
    try:
        sample.execute(update(Passage).where(Passage.ref == "BG 2.30").values(status="draft"))
        assert check(sample, f"श्रीभगवानुवाच\n{V47}").verdict == "close_match"
    finally:
        nested.rollback()


FALSE_LINE = "सर्वे जनाः सुखं यान्तु मा कश्चिद्दुःखमाप्नुयात्"
FIVE = lines("BG 2.5", 4).split("\n")
SECOND_48 = " ".join(PADAS["BG 2.48"][1:])
END_48 = ENGLISH["BG 2.48"].split(" Dhananjaya, ")[1]
BEFORE_NEVER, AFTER_NEVER = ENGLISH["BG 2.47"].split(" never ")
ATTACKS = [
    *(f"{word}\n{V47}" for word in ("not", "न", "na", "मा", "नहीं", "இல்லை", "нет")),
    *(f"{V47}\n{word}" for word in ("not", "न", "na", "मा", "नहीं", "இல்லை", "нет")),
    *(f"{V47}\n{word}\n{V48}" for word in ("not", "न", "na", "मा")),
    *(f"{bare(V47)} {word} {bare(V48)}" for word in ("not", "न", "मा")),
    f"न\n{lines('BG 2.47', 4)}",
    f"{V47}\n\nन\n\n{V48}",
    f"{V47} ॥ न ॥ {V48}",
    f"{V47}\n{FALSE_LINE}\n{V48}",
    f"{V47}\n{FALSE_LINE} ॥\n{V48}",
    # A word in a different place, an added word, and a word that is not there.
    f"{V47}\n{V48.replace('योगस्थः कुरु', 'कुरु योगस्थः')}",
    f"{V47}\n{V48.replace('कुरु', 'मा कुरु')}",
    f"{V47}\n{V48.replace('कुरु ', '')}",
    f"{V47}\n{V48.replace('स्थः', 'स्थ:', 1).replace('समो', 'असमो')}",
    f"{V47}\n{V48.replace('त्यक्त्वा', 'त्यक्त्वा:')}",
    # The lines of one verse: one line is not there, or the sequence is different.
    "\n".join(lines("BG 2.5", 4).split("\n")[i] for i in (0, 1, 3)),
    "\n".join(lines("BG 2.5", 4).split("\n")[i] for i in (0, 2, 3)),
    "\n".join(lines("BG 2.5", 2).split("\n")[::-1]),
    "\n\n".join(lines("BG 2.5", 2).split("\n")[::-1]),
    " ॥ ".join(lines("BG 2.5", 4).split("\n")[i] for i in (0, 1, 3)),
    # The last word of the first verse is not there.
    f"{bare(V47).rsplit(' ', 1)[0]}\n{bare(V48)}",
    # One half of two different verses.
    f"{HALF_47} ।\n{' '.join(PADAS['BG 2.48'][1:])}",
    f"{HALF_47} {' '.join(PADAS['BG 2.48'][1:])}",
    # The second half of a verse, and the first half of a verse that is not the next one.
    f"{bare(PADAS['BG 2.48'][1])}\n{HALF_47}",
    f"{bare(PADAS['BG 2.48'][1])} {HALF_47}",
    # Other words near a reference or a speaker.
    f"{V47}\n(na BG 2.47)\n{V48}",
    f"{V47}\nnot BG 2.47\n{V48}",
    f"{V47} (Ramayana 2.47)\n{V48}",
    f"{V47}\n{ENGLISH['BG 2.47'].replace('never ', '')}",
    f"{V47}\nnot\n{ENGLISH['BG 2.47']}",
    # Two texts mixed line by line. The second text must not hide the words that are not there.
    f"{FIVE[0]} {FIVE[1]}\n{ENGLISH['BG 2.5']}\n{FIVE[3]}",
    f"{FIVE[0]} {FIVE[1]}\n\n{ENGLISH['BG 2.5']}\n\n{FIVE[3]}",
    f"{FIVE[0]}\n{iast(FIVE[0])}\n{FIVE[2]}",
    f"{FIVE[0]}\n\n{V47}\n\n{FIVE[2]}",
    f"{FIVE[0]} ॥ {V47} {ENGLISH['BG 2.47']}\n\n{FIVE[2]}",
    f"{bare(PADAS['BG 2.47'][1])}\n{ENGLISH['BG 2.47']}\n{HALF_47}",
    f"{HALF_47}\n{ENGLISH['BG 2.47']}\n{' '.join(PADAS['BG 2.48'][1:])}",
    # A clear limit between the first half of a verse and the second half of the next verse.
    f"{HALF_47}\n\n{SECOND_48}",
    f"{HALF_47} ॥ {SECOND_48}",
    f"{HALF_47} (BG 2.47)\n{SECOND_48}",
    f"{HALF_47}\nKrishna said:\n{SECOND_48}",
    f"{HALF_47}\n\n{ENGLISH['BG 2.47']}\n\n{SECOND_48}",
    f"{HALF_47}\n\n{ENGLISH['BG 2.47']}\n\nKrishna said:\n{SECOND_48}",
    f"{HALF_47}\n\n{iast(SECOND_48)}",
    # The same in a translation, and in two languages.
    f"{BEFORE_NEVER}\n\n{END_48}",
    f"{BEFORE_NEVER}\n\n{V47}\n\n{END_48}",
    f"{HALF_47}\n\n{END_48}",
    f"{BEFORE_NEVER}\n{V47}\n{AFTER_NEVER}",
    f"{BEFORE_NEVER}\n\n{V47}\n\n{AFTER_NEVER}",
    # A speaker line and a negation.
    f"श्रीभगवानुवाच न\n{V47}",
    f"श्रीभगवान् न उवाच\n{V47}",
    f"न\nश्रीभगवानुवाच\n{V47}",
    f"Krishna said:\nnot\n{V47}",
    f"Krishna said: न {V47}",
    f"{V47}\nKrishna said:\nन\n{V48}",
    # Letters in a circle or in a square are symbols in Unicode, but a reader sees a word.
    f"{V47}\n\U0001f17d\U0001f17e\U0001f183\n{V48}",
    f"{V47}\n\u24dd\u24de\u24e3",
    f"{V47} \u24dd\u24de\u24e3 {V48}",
    f"{V47}\n\U0001f13d\U0001f13e\U0001f143 BG 2.47\n{V48}",
    f"{V47}\nBG 2.47 \u24dd\u24de\u24e3",
    f"\u24dd\u24de\u24e3 {ENGLISH['BG 2.47']}",
    f"\u24dd\u24de\u24e3श्रीभगवानुवाच\n{V47}",
    f"{V47}न{V48}",
    f"{V47}\nｎｏｔ\n{V48}",
    f"{V47}\nऽ\n{V48}",
    f"{V47}\nः\n{V48}",
]


@pytest.mark.parametrize("text", ATTACKS)
def test_other_words_are_never_found(sample, text):
    result = check(sample, text)
    assert result.verdict == "close_match"


def test_each_word_between_two_verses_prevents_found(sample):
    # One word at each line limit and between the verses.
    parts = lines("BG 2.47", 4).split("\n") + lines("BG 2.48", 4).split("\n")
    for at in range(len(parts) + 1):
        for word in ("न", "na", "not"):
            text = "\n".join([*parts[:at], word, *parts[at:]])
            assert check(sample, text).verdict == "close_match", (at, word)


def test_a_paste_with_no_verse_is_not_found(sample):
    result = check(
        sample, "Be the change that you wish to see\n\nWhere there is love there is life"
    )
    assert (result.verdict, shape(result)) == ("not_found", [("not_found", None)] * 2)


def test_a_reference_does_not_help_other_words(sample):
    result = check(sample, "Bhagavad Gita 2.47\nBe the change that you wish to see")
    assert (result.verdict, result.parts) == ("not_found", [])


def test_two_references(sample):
    result = check(sample, "BG 2.47\nBG 2.48")
    assert (result.verdict, shape(result)) == ("found", TWO)
    assert all(p.results[0].match_kind == "reference" for p in result.parts)


@pytest.mark.parametrize("count", [2, 4])
def test_one_verse_on_more_lines_has_no_parts(sample, count):
    result = check(sample, lines("BG 2.47", count))
    assert (result.verdict, result.parts) == ("found", [])
    changed = check(sample, lines("BG 2.47", count).replace("फलेषु", "कर्मसु"))
    assert (changed.verdict, changed.parts) == ("close_match", [])
    assert changed.results[0].passage.ref == "BG 2.47"


@pytest.mark.parametrize("ref", ["BG 2.1", "BG 2.2", "BG 2.10", "BG 2.55"])
@pytest.mark.parametrize("limit", [" ", "\n"])
def test_one_changed_verse_with_its_speaker_line_has_no_parts(sample, ref, limit):
    verse = limit.join(PADAS[ref])
    for word in re.finditer(r"\S{4,}", verse):
        # Remove the second character of the word. It is a letter or a sign, not a space.
        text = verse[: word.start() + 1] + verse[word.start() + 2 :]
        assert parse_letters(text).base != parse_letters(verse).base
        result = check(sample, text)
        assert (result.verdict, result.parts) == ("close_match", []), text
        assert result.results[0].passage.ref == ref


def test_a_changed_translation_with_its_speaker_has_no_parts(sample):
    result = check(sample, ENGLISH["BG 2.54"].replace("stable", "weak", 1))
    assert (result.verdict, result.parts) == ("close_match", [])


def test_the_parts_hold_all_the_letters():
    # A property test on each pair of sample verses, with different limits.
    verses = list(PADAS.values())
    limits = [
        "\n",
        "\n\n",
        " ॥ ",
        " ॥ ४७ ॥ ",
        " ",
        " BG 2.4 ",
        "\n* – *\n",
        " Krishna said: ",
        "\r\n",
    ]
    for number, (first, second) in enumerate(zip(verses, verses[1:], strict=False)):
        text = "\n".join(first) + limits[number % len(limits)] + " ".join(second)
        pieces = split(text, [(m, m + 6) for m in [text.find("BG 2.4")] if m >= 0])
        assert "".join(text[p.start : p.end] for p in pieces) == text
        assert len(pieces) > 1
        bases = [parse_letters(text[p.start : p.end]).base for p in pieces]
        if "BG" not in text and "Krishna" not in text:
            assert "".join(bases) == parse_letters(text).base


def test_the_letters_of_the_result_parts(sample):
    refs = list(PADAS)
    for first, second in zip(refs[::9], refs[1::9], strict=False):
        text = f"hello\n{lines(first, 4)} न\n{lines(second)}"
        result = check(sample, text)
        assert "".join(parse_letters(p.text).base for p in result.parts[1:]) == (
            parse_letters(text.split("\n", 1)[1]).base
        )
        assert result.verdict == "close_match"


def test_more_than_twelve_parts_gives_the_result_of_the_full_text(sample):
    words = ["love", "peace", "truth", "light"] * 4
    few = check(sample, "\n\n".join([V47, *words[: MAX_PARTS - 1]]))
    assert (few.verdict, len(few.parts)) == ("close_match", 12)
    many = check(sample, "\n\n".join([V47, *words[:MAX_PARTS]]))
    assert many.parts == []
    assert many.verdict != "found"


SEPARATORS = [
    "॥",
    "।",
    "\n",
    " \n",
    "|",
    "'",
    "a\n",
    "न।",
    "1 ",
    "BG 1.1 ",
    ": ",
    "a न ",
    "“",
    "\r",
]


@pytest.mark.parametrize("unit", SEPARATORS)
def test_a_long_run_of_separators_is_not_slow(sample, unit):
    text = (unit * 1000)[:1000]
    start = time.process_time()
    result = check_quote(sample, f"x{text[1:]}", FakeEmbedder())
    # The CPU time of the process does not grow when the machine has other work (m124).
    assert time.process_time() - start < 1
    assert result.parts == [] or len(result.parts) <= MAX_PARTS


def test_a_full_input_is_not_slow(sample):
    for text in ("\n".join(lines(ref, 4) for ref in list(PADAS)[:11])[:1000], FALSE_LINE * 25):
        start = time.process_time()
        check_quote(sample, text[:1000], FakeEmbedder())
        assert time.process_time() - start < 2


class Counting(FakeEmbedder):
    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return super().embed(texts)


def test_the_embedder_gets_one_batch(sample):
    embedder = Counting()
    check(sample, f"{V47}\nhello to all of you\n\nहम सब का दिन शुभ हो\n\n{V48}", embedder)
    assert len(embedder.calls) == 1
    assert {"hello to all of you", "हम सब का दिन शुभ हो"} <= set(embedder.calls[0])
    assert V47 not in embedder.calls[0]
    embedder.calls.clear()
    check(sample, f"{V47}\n{V48}", embedder)
    assert embedder.calls == []


def test_an_embedder_error_does_not_stop_the_parts(sample):
    class Broken:
        def embed(self, texts):
            raise EmbedError("down")

    text = f"{V47}\nhello to all of you"
    result = check(sample, text, Broken())
    assert (result.verdict, shape(result)) == ("close_match", [TWO[0], ("not_found", None)])


def test_a_semantic_match_of_a_part_is_never_found(sample):
    class Same(FakeEmbedder):
        def embed(self, texts):
            return [self._vector(V48) for _ in texts]

    result = check(sample, f"{V47}\nhello to all of you", Same())
    assert (result.verdict, result.parts[1].verdict) == ("close_match", "close_match")
    assert result.parts[1].results[0].match_kind == "semantic"


def test_the_number_of_queries_has_a_limit(sample):
    count = 0

    def add(*_):
        nonlocal count
        count += 1

    connection = sample.connection()
    event.listen(connection, "before_cursor_execute", add)
    try:
        check_quote(sample, "\n\n".join(["hello to all of you"] * 30), FakeEmbedder())
        check_quote(sample, "\n".join(["hello to all of you"] * 45), FakeEmbedder())
    finally:
        event.remove(connection, "before_cursor_execute", add)
    assert count < 400


@pytest.mark.parametrize(
    ("text", "is_part"),
    [
        (V47, False),
        (HALF_47, True),
        (iast(HALF_47), True),
        (" ".join(PADAS["BG 2.55"]), False),
        (" ".join(PADAS["BG 2.55"][1:]), False),  # only the speaker line is not there
        (PADAS["BG 2.55"][1], True),
        (ENGLISH["BG 2.47"], False),
        (" ".join(ENGLISH["BG 2.47"].split()[:10]), True),
        ("BG 2.47", False),
    ],
)
def test_the_part_note(sample, text, is_part):
    result = check(sample, text)
    assert (result.verdict, result.results[0].is_part) == ("found", is_part)


def test_a_short_exact_part_is_a_close_match_with_the_part_flag(sample):
    # m96: 8 to 11 letters.
    best = check(sample, "मा फलेषु").results[0]
    assert (best.score, best.is_part) == (100, True)
    result = check(sample, HALF_47.replace("मा", "ना"))
    assert (result.verdict, result.results[0].is_part) == ("close_match", False)


@pytest.mark.parametrize(
    ("text", "typed_ref"),
    [
        (f"{HALF_47} (BG 12.5)", "BG 12.5"),
        (f"गीता १२.५: {HALF_47}", "BG 12.5"),
        (f"{ENGLISH['BG 2.47']} — Bhagavad Gita 2.48", "BG 2.48"),
        (f"{HALF_47} BG 2.48-50", "BG 2.48-50"),
        (f"BG 2.47 {HALF_47} BG 2.49", "BG 2.49"),
        (f"{HALF_47.replace('फलेषु', 'पलेषु')} (BG 12.5)", "BG 12.5"),
        (f"{HALF_47} (BG 2.47)", None),
        (f"{HALF_47} (BG 2.46-48)", None),
        (HALF_47, None),
        ("BG 2.47", None),
    ],
)
def test_a_wrong_reference(sample, text, typed_ref):
    result = check(sample, text)
    assert result.results[0].passage.ref == "BG 2.47"
    assert result.results[0].typed_ref == typed_ref
    assert result.verdict == ("close_match" if "पलेषु" in text else "found")


@pytest.mark.parametrize(
    ("text", "typed"),
    [
        (f"{V47} (BG 2.48)\n{V48} (BG 2.47)", ["BG 2.48", "BG 2.47"]),
        (f"BG 2.48\n{V47}\nBG 2.48\n{V48}", ["BG 2.48", None]),
        (f"{V47}\nBG 2.47\n{V48}\nBG 3.5", [None, "BG 3.5"]),
        (f"{V47}\n\nBG 2.47\n{V48}", [None, "BG 2.47"]),
        (f"{V47}\n- BG 2.47 {V48}", [None, None]),
        (f"{V47} BG 2.48:\n{V48}", [None, None]),
        (f"{V47}\nBG 2.47\n\nBG 2.48:\n{V48}", [None, None]),
    ],
)
def test_a_wrong_reference_of_a_part(sample, text, typed):
    result = check(sample, text)
    assert (result.verdict, shape(result)) == ("found", TWO)
    assert [p.results[0].typed_ref for p in result.parts] == typed


def test_a_speaker_line_with_a_reference(sample):
    result = check(sample, f"Krishna said (BG 3.5): {V47}")
    assert result.verdict == "found"
    assert result.parts[-1].results[0].typed_ref == "BG 3.5"


SECOND_47 = bare(PADAS["BG 2.47"][1])


@pytest.mark.parametrize("separator", ["\n", "\n\n", " ॥ ", f"\n\n{V49}\n\n", f"\n{V49}\n{V49}\n"])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        (SECOND_47, HALF_48),  # the verses are consecutive
        (bare(SECOND_48), HALF_47),
        (HALF_47, HALF_48),
        (HALF_47, SECOND_48),
        (iast(SECOND_47), HALF_48),
        (SECOND_47, ENGLISH["BG 2.48"].split(", renouncing")[0]),
        (AFTER_NEVER, ENGLISH["BG 2.48"].split(", renouncing")[0]),
    ],
)
def test_halves_of_two_verses_are_never_found(sample, first, second, separator):
    """Ruling R51 and m118."""
    result = check(sample, f"{first}{separator}{second}")
    assert (result.verdict, {p.verdict for p in result.parts}) == ("close_match", {"found"})


def test_the_halves_of_one_verse_stay_found(sample):
    for text in (
        f"{HALF_47}\n\n{SECOND_47}\n\n{V48}",
        f"{V48}\n{HALF_47}\n{iast(HALF_47)}",
        f"{HALF_47}\n\n{V48}",
        f"{HALF_47}\n\n{ENGLISH['BG 2.48']}",
    ):
        assert check(sample, text).verdict == "found", text


LABELS = ["Translation:", "Meaning:", "अर्थ:", "अनुवाद:", "भावार्थ:"]


@pytest.mark.parametrize("label", [*LABELS, "translation :", "*MEANING:*", "_Meaning_ ："])
@pytest.mark.parametrize("limit", ["\n", "\n\n", "\r\n"])
def test_a_heading_does_not_count(sample, label, limit):
    """m114: the line has only a known label and a colon."""
    for text, expected in (
        ([V47, label, ENGLISH["BG 2.47"]], ["BG 2.47"] * 2),
        ([V47, label, V48], ["BG 2.47", "BG 2.48"]),
        ([label, V47, V48, label], ["BG 2.47", "BG 2.48"]),
        ([V47, "(BG 2.47)", label, ENGLISH["BG 2.47"]], ["BG 2.47"] * 2),
    ):
        result = check(sample, limit.join(text))
        assert (result.verdict, shape(result)) == ("found", [("found", ref) for ref in expected])
    # The heading is at the start of the part after it.
    result = check(sample, limit.join([V47, label, ENGLISH["BG 2.47"]]))
    assert result.parts[0].text == V47
    assert result.parts[1].text.startswith(label)
    for text in ([label, V47], [V47, label], [label, label, V47]):
        result = check(sample, limit.join(text))
        assert (result.verdict, result.parts) == ("found", [])
        assert result.results[0].passage.ref == "BG 2.47"


@pytest.mark.parametrize("label", LABELS)
def test_a_heading_does_not_join_two_texts(sample, label):
    for text in (
        f"{HALF_47}\n{label}\n{SECOND_48}",
        f"{HALF_47}\n{label}\n{HALF_48}",
        # A reader can read the label as a word of the verse.
        f"{HALF_47}\n{label}\n{SECOND_47}",
        f"{FIVE[0]}\n{label}\n{FIVE[1]}\n{FIVE[2]}\n{FIVE[3]}",
        f"{BEFORE_NEVER}\n{label}\nnever {AFTER_NEVER}",
        f"Krishna said:\n{label}\nन\n{V47}",
    ):
        assert check(sample, text).verdict == "close_match", text


@pytest.mark.parametrize(
    "line",
    [
        "Translation",
        "No translation:",
        "Not the meaning:",
        "Translation: not",
        "Translation: Meaning:",
        "Wrong:",
        "Translations:",
        "अर्थ",
        "अर्थः",
        "अनर्थ:",
        "न अर्थ:",
        "अर्थ: न",
        "अनुवाद नहीं:",
        "Trans\nlation:",
        "ⓝⓞⓣ Translation:",
    ],
)
def test_other_words_on_the_line_of_a_heading_count(sample, line):
    assert check(sample, f"{V47}\n{line}\n{ENGLISH['BG 2.47']}").verdict == "close_match"
    assert check(sample, f"{V47}\n{line}\n{V48}").verdict == "close_match"


def test_a_heading_alone_locates_nothing(sample):
    result = check(sample, "Translation:")
    assert (result.verdict, result.results, result.parts) == ("not_found", [], [])
    result = check(sample, "अर्थ:\nMeaning:")
    assert (result.verdict, result.input_too_short) == ("not_found", True)


def test_each_part_has_its_compared_text(sample):
    """m71: the search key has only one script."""
    result = check(sample, f"{V47}\nhello{HALF_48.replace('कुरु', 'कृरु')}")
    assert result.compared_text is None
    assert [p.compared_text for p in result.parts] == [None, HALF_48.replace("कुरु", "कृरु")]


def test_the_translations_do_not_need_a_query_for_each_one(sample):
    """m112: a short line can be in 200 translations. One query must read all their verses."""
    statements = []

    def note(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = sample.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        check(sample, f"thou shouldst not\n\n{ENGLISH['BG 2.47']} zzzz")
    finally:
        event.remove(connection, "before_cursor_execute", note)
    assert sum("thou shouldst not" in text.lower() for text in ENGLISH.values()) > 3
    assert not [s for s in statements if "passages.item_id = " in s]


def test_a_long_paste_parses_only_the_verses_that_can_be_in_it(sample, monkeypatch):
    """m115: the parse of 50 verses for each part was the slowest step of the program."""
    text = " ".join(line.replace("त", "प") for n in range(40, 46) for line in PADAS[f"BG 2.{n}"])
    parsed = []
    monkeypatch.setattr(
        parts, "stored_letters", lambda line: parsed.append(line) or parse_letters(line)
    )
    result = check(sample, bare(f"{V47} {text}"))
    assert shape(result)[0] == ("found", "BG 2.47")
    verses = {ref for line in parsed for ref, padas in PADAS.items() if line in padas}
    assert "BG 2.47" in verses
    # Two verses of the paste have a line without the changed letter.
    assert len(verses) <= 3
