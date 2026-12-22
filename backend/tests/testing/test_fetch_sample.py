import pytest

from seed.fetch_sample import ParseError, check_count, parse_english, parse_sanskrit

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
