import pytest

from seed.fetch_sample import (
    ParseError,
    check_count,
    parse_english,
    parse_sanskrit,
    use_sanskrit_numbers,
)

SANSKRIT = """== chapter ==
<poem>
ॐ
श्रीपरमात्मने नमः

'''अर्जुन उवाच'''
एवं सततयुक्ता ये ।
तेषां के योगवित्तमाः ॥१२- १॥
</poem>
Commentary text.
<poem>
'''श्रीभगवानुवाच'''
मय्यावेश्य मनो ये मां ।
ते मे युक्ततमा मताः ॥१२- २॥
</poem>
<poem>
ॐ तत्सदिति द्वादशोऽध्यायः ॥ १२ ॥
</poem>
"""

ENGLISH = """<div class="mw-parser-output"><div class="ws-noexport">Header (9)</div>
<div class="prp-pages-output" lang="en"><p><span>TWELFTH DISCOURSE.</span></p>
<div class="wst-lang" lang="sa"><p>एवं ॥ १ ॥</p></div>
<div class="wst-center"><p>Arjuna said:</p></div>
<p>Those <style>.x{}</style><span title="[sic]">whether</span> of
these? <span class="wst-floatright"><span>(1)</span></span></p>
<div class="wst-lang" lang="sa"><p>मय्या ॥ २ ॥</p></div>
<p>They who with mind<sup class="reference"><a>[1]</a></sup> fixed
<span class="pagenum">&#8203;179</span>on Me. <span class="wst-floatright">(2)</span></p>
<p>Thus in the glorious discourse.</p></div></div>"""


def test_parse_sanskrit_keeps_the_source_lines():
    assert parse_sanskrit(SANSKRIT, 12) == {
        1: ["अर्जुन उवाच", "एवं सततयुक्ता ये ।", "तेषां के योगवित्तमाः ॥"],
        2: ["श्रीभगवानुवाच", "मय्यावेश्य मनो ये मां ।", "ते मे युक्ततमा मताः ॥"],
    }


def test_parse_sanskrit_keeps_the_hyphen_at_a_pada_break():
    """The source has a hyphen at some pada breaks, for example in BG 2.6 (m91)."""
    text = SANSKRIT.replace("ते मे युक्ततमा मताः", "ते मे युक्ततमा- मताः")
    assert parse_sanskrit(text, 12)[2] == [
        "श्रीभगवानुवाच",
        "मय्यावेश्य मनो ये मां ।",
        "ते मे युक्ततमा- मताः ॥",
    ]


def test_parse_sanskrit_stops_at_a_missing_verse():
    with pytest.raises(ParseError, match="BG 12.2"):
        parse_sanskrit(SANSKRIT.replace("॥१२- २॥", "॥१२- ३॥"), 12)


def test_parse_sanskrit_stops_at_an_unknown_line():
    with pytest.raises(ParseError, match="BG 12.2"):
        parse_sanskrit(SANSKRIT.replace("मय्यावेश्य", "{{note}}"), 12)


def test_parse_english_reads_numbered_verses_only():
    assert parse_english(ENGLISH, 12) == {
        1: "Arjuna said: Those whether of these?",
        2: "They who with mind fixed on Me.",
    }


def test_parse_english_stops_at_a_missing_verse():
    with pytest.raises(ParseError, match="BG 12.2"):
        parse_english(ENGLISH.replace("(2)", "(3)"), 12)


def test_check_count_stops_at_the_first_verse_that_is_not_in_both_sources():
    check_count(12, {1, 2}, {1, 2}, 2)
    with pytest.raises(ParseError, match="BG 12.2"):
        check_count(12, {1, 2}, {1}, 2)
    with pytest.raises(ParseError, match="BG 12.3"):
        check_count(12, {1, 2, 3}, {1, 2, 3}, 2)


def test_parse_sanskrit_reads_four_lines_and_a_speaker_inside_a_verse():
    """BG 8.10 has four lines. BG 1.21 has a speaker after its first line."""
    four = SANSKRIT.replace(
        "एवं सततयुक्ता ये ।\nतेषां के योगवित्तमाः",
        "एवं सतत\nयुक्ता ये ।\nतेषां के-\nयोगवित्तमाः",
    )
    assert parse_sanskrit(four, 12)[1] == [
        "अर्जुन उवाच",
        "एवं सतत",
        "युक्ता ये ।",
        "तेषां के-",
        "योगवित्तमाः ॥",
    ]
    inside = SANSKRIT.replace("तेषां के", "अर्जुन उवाच\nतेषां के").replace("'''अर्जुन उवाच'''\n", "")
    assert parse_sanskrit(inside, 12)[1] == [
        "एवं सततयुक्ता ये ।",
        "अर्जुन उवाच",
        "तेषां के योगवित्तमाः ॥",
    ]


def test_parse_sanskrit_stops_at_three_lines():
    with pytest.raises(ParseError, match="BG 12.2"):
        parse_sanskrit(SANSKRIT.replace("मय्यावेश्य मनो", "मय्यावेश्य\nमनो"), 12)


def test_parse_sanskrit_permits_a_joiner_and_removes_the_chapter_title():
    text = SANSKRIT.replace("\nॐ\n", "\nॐ\nअथ श्रीमद्भगवद्गीता\nप्रथमोऽध्यायः\n", 1)
    text = text.replace("मय्यावेश्य", "मय्\u200cयावेश्य")
    verses = parse_sanskrit(text, 12)
    assert verses[1][0] == "अर्जुन उवाच"
    assert verses[2][1] == "मय्\u200cयावेश्य मनो ये मां ।"


@pytest.mark.parametrize("number", ["(1", "1)"])
def test_parse_english_reads_a_number_with_one_bracket(number):
    assert parse_english(ENGLISH.replace("(1)", number), 12) == parse_english(ENGLISH, 12)


def test_parse_english_corrects_only_the_known_misprints():
    """BG 17.19 has the printed number 20. BG 10.31 has no number."""
    start = "".join(
        f'<div lang="sa">क</div><p>Text {n}. <span class="wst-floatright">({n})</span></p>'
        for n in range(1, 31)
    )
    page = '<div class="prp-pages-output">' + start + "{}</div>"
    verse = '<div lang="sa">क</div><p>Text {}. <span class="wst-floatright">{}</span></p>'
    gap = page.format(verse.format(31, "<i></i>") + verse.format(32, "(32)"))
    assert parse_english(gap, 10)[31] == "Text 31."
    with pytest.raises(ParseError, match="BG 9.31"):
        parse_english(gap, 9)
    wrong = page.replace("(19)", "(20)").format("")
    assert parse_english(wrong, 17)[19] == "Text 19."
    with pytest.raises(ParseError, match="BG 16.19"):
        parse_english(wrong, 16)


def test_chapter_13_gets_the_sanskrit_numbers():
    """Besant counts the question of Arjuna as BG 13.1. The Sanskrit page does not have it."""
    assert use_sanskrit_numbers(13, {1: "question", 2: "a", 3: "b"}) == {1: "a", 2: "b"}
    assert use_sanskrit_numbers(12, {1: "a", 2: "b"}) == {1: "a", 2: "b"}


def test_parse_english_skips_a_sanskrit_line_before_the_sanskrit_block():
    """A page break splits the Sanskrit of BG 1.28 into a span and a block."""
    page = ENGLISH.replace(
        '<div class="wst-lang" lang="sa"><p>मय्या',
        '<p><span lang="sa">मय्या ।</span></p><div class="wst-lang" lang="sa"><p>मय्या',
    )
    assert page != ENGLISH
    assert parse_english(page, 12) == parse_english(ENGLISH, 12)


def test_parse_english_ignores_the_colophon_before_a_last_sanskrit_block():
    """Chapter 18 has a Sanskrit line after its colophon."""
    page = ENGLISH.replace(
        "Thus in the glorious discourse.</p>",
        'Thus in the glorious Upanishads of the Bhagavad-Gita.</p><div lang="sa">ॐ</div>',
    )
    assert page != ENGLISH
    assert parse_english(page, 12) == parse_english(ENGLISH, 12)


def test_parse_english_stops_before_it_loses_a_latin_word():
    page = ENGLISH.replace("fixed", '<span lang="sa">Atman</span> fixed')
    with pytest.raises(ParseError, match="BG 12.2.*Atman"):
        parse_english(page, 12)
