import time
from pathlib import Path

import pytest

from app.errors import AppError
from app.modules.intake.parsers import parse_pdf_text, parse_plain, parse_tei
from app.modules.intake.parsers.models import ParseResult
from app.modules.intake.parsers.tei import _read_tree
from app.modules.search.letters import is_letter

FIXTURES = Path(__file__).parent.parent / "fixtures"


def letters(text: str) -> str:
    return "".join(char for char in text if is_letter(char))


def test_plain_three_marker_forms() -> None:
    text = "अ ब । क ख ॥ २.४७ ॥\nग घ ॥२-४८॥\nङ च || 2.49 ||\n"
    result = parse_plain(text, "BG")
    assert result.issues == []
    assert [(p.ref, p.chapter, p.verse) for p in result.passages] == [
        ("BG 2.47", 2, 47),
        ("BG 2.48", 2, 48),
        ("BG 2.49", 2, 49),
    ]
    assert result.passages[0].padas == ["अ ब ।", "क ख"]
    assert result.passages[0].page_number is None


def test_text_without_marker_is_an_issue() -> None:
    result = parse_plain("अ ब ॥ १.१ ॥\n\nक ख ग\n", "BG")
    assert [p.ref for p in result.passages] == ["BG 1.1"]
    assert [(i.line, i.code) for i in result.issues] == [(3, "no_reference")]
    assert result.issues[0].text == "क ख ग"


def test_tei_lines_become_padas() -> None:
    result = parse_tei((FIXTURES / "sample_tei.xml").read_bytes(), "BG")
    assert result.issues == []
    first, second = result.passages
    assert first.ref == "BG 2.47"
    assert (first.chapter, first.verse) == (2, 47)
    assert first.padas[1] == "मा फलेषु कदाचन ।"
    assert len(first.padas) == 4
    assert second.ref == "BG 2.20"
    assert (second.chapter, second.verse) == (2, 20)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_tei_doctype_is_rejected(encoding: str) -> None:
    xml = '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>'
    with pytest.raises(AppError) as caught:
        parse_tei(xml.encode(encoding), "BG")
    assert (caught.value.status, caught.value.code) == (422, "xml_not_allowed")


def test_tei_bad_xml_is_rejected() -> None:
    with pytest.raises(AppError) as caught:
        parse_tei(b"<a><b></a>", "BG")
    assert (caught.value.status, caught.value.code) == (422, "invalid_xml")


def test_parsed_text_is_unchanged() -> None:
    source = (FIXTURES / "sample.txt").read_text(encoding="utf-8")
    result = parse_plain(source, "BG")
    assert [p.ref for p in result.passages] == ["BG 2.47", "BG 2.20"]
    joined = "".join("".join(p.padas) for p in result.passages)
    assert letters(joined) == letters(source)


def test_duplicate_ref_in_file_is_an_issue() -> None:
    result = parse_plain("अ ॥ १.१ ॥\nब ॥ 1.1 ॥\n", "BG")
    assert [p.padas for p in result.passages] == [["अ"]]
    assert [(i.line, i.code) for i in result.issues] == [(2, "duplicate_ref")]


def test_pdf_verse_over_a_page_break_has_its_first_page() -> None:
    pages = ["अ ॥ १.१ ॥\nक ख", "ग घ ॥ १.२ ॥\nङ"]
    result = parse_pdf_text(pages, "BG")
    assert [(p.ref, p.page_number) for p in result.passages] == [("BG 1.1", 1), ("BG 1.2", 1)]
    assert result.passages[1].padas == ["क ख", "ग घ"]
    assert [(i.code, i.line) for i in result.issues] == [("no_reference", 4)]


def codes(result: ParseResult) -> list[tuple[int, str]]:
    return [(issue.line, issue.code) for issue in result.issues]


def test_plain_two_single_danda_marker_is_a_marker() -> None:
    result = parse_plain("ब ।। १.२ ।।\n", "BG")
    assert result.issues == []
    assert [(p.ref, p.padas) for p in result.passages] == [("BG 1.2", ["ब"])]


@pytest.mark.parametrize("marker", ["॥ २.४७-४८ ॥", "॥ 1.2.3 ॥", "॥ ७ ॥", "॥ १.२"])
def test_plain_bad_marker_is_an_issue_and_keeps_its_text(marker: str) -> None:
    result = parse_plain(f"ब {marker}\nक ॥ १.३ ॥\n", "BG")
    assert [(p.ref, p.padas) for p in result.passages] == [("BG 1.3", ["क"])]
    assert codes(result) == [(1, "bad_reference")]
    assert "ब" in result.issues[0].text
    assert marker.split()[1] in result.issues[0].text


def test_plain_blank_line_inside_the_text_of_a_verse_is_an_issue() -> None:
    result = parse_plain("अ ॥ १.१ ॥\nअथ द्वितीयः\n\nक ख ॥ १.२ ॥\n", "BG")
    assert result.passages[1].padas == ["अथ द्वितीयः", "क ख"]
    assert codes(result) == [(2, "check_text")]


def test_plain_double_danda_without_number_is_not_an_issue() -> None:
    result = parse_plain("अ ब ॥\nक ख ॥ १.१ ॥\n", "BG")
    assert result.issues == []
    assert len(result.passages) == 1


def test_plain_each_trailing_line_is_an_issue() -> None:
    result = parse_plain("अ ॥ १.१ ॥\nक\nख\n", "BG")
    assert codes(result) == [(2, "no_reference"), (3, "no_reference")]


def tei(body: str) -> bytes:
    return (
        f'<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body>{body}</body></text></TEI>'.encode()
    )


def test_tei_ref_has_chapter_and_verse() -> None:
    result = parse_tei(tei('<lg n="bg2.20"><l>अ</l></lg>'), "BG")
    assert [(p.ref, p.chapter, p.verse) for p in result.passages] == [("BG 2.20", 2, 20)]


@pytest.mark.parametrize("name", ["1.2.3", "7", "2.47-48", "abc"])
def test_tei_bad_name_is_an_issue(name: str) -> None:
    result = parse_tei(tei(f'<lg n="{name}"><l>अ</l></lg>'), "BG")
    assert result.passages == []
    assert [issue.code for issue in result.issues] == ["bad_reference"]


def test_tei_line_in_a_wrapper_is_read() -> None:
    result = parse_tei(tei('<lg n="1.2"><seg><l>अ</l></seg><app><l>ब</l></app></lg>'), "BG")
    assert result.issues == []
    assert result.passages[0].padas == ["अ", "ब"]


def test_tei_nested_groups_do_not_repeat_text() -> None:
    result = parse_tei(tei('<lg n="1.1"><l>अ</l><lg n="1.2"><l>ब</l></lg></lg>'), "BG")
    assert result.issues == []
    assert [(p.ref, p.padas) for p in result.passages] == [("BG 1.1", ["अ"]), ("BG 1.2", ["ब"])]


def test_tei_group_without_lines_is_an_issue() -> None:
    result = parse_tei(tei('<lg n="1.2">अ ब</lg>'), "BG")
    assert result.passages == []
    assert [issue.code for issue in result.issues] == ["empty_verse"]


def test_tei_line_outside_a_group_is_an_issue() -> None:
    result = parse_tei(tei("<p><l>अ</l></p>"), "BG")
    assert result.passages == []
    assert [issue.code for issue in result.issues] == ["stray_line"]


def test_tei_text_outside_the_lines_is_an_issue() -> None:
    """N4: no text is lost without an issue."""
    result = parse_tei(tei('<lg n="1.2"><l>अ</l>loose<p>para</p></lg>'), "BG")
    assert [p.padas for p in result.passages] == [["अ"]]
    assert [issue.code for issue in result.issues] == ["check_text"]
    assert "loose" in result.issues[0].text
    assert "para" in result.issues[0].text


def test_tei_heading_in_a_group_is_an_issue() -> None:
    result = parse_tei(tei('<lg n="1.2"><head>Title</head><l>अ</l></lg>'), "BG")
    assert [issue.code for issue in result.issues] == ["check_text"]
    assert result.issues[0].text == "Title"


def test_tei_text_in_an_outer_group_with_a_nested_group_is_an_issue() -> None:
    result = parse_tei(tei('<lg n="1">loose<lg n="1.3"><l>अ</l></lg></lg>'), "BG")
    assert [p.ref for p in result.passages] == ["BG 1.3"]
    assert [issue.code for issue in result.issues] == ["empty_verse"]
    assert result.issues[0].text == "loose"


def test_tei_readings_are_an_issue_and_only_the_lemma_is_used() -> None:
    """N3."""
    body = '<lg n="1.2"><app><lem><l>अ</l></lem><rdg><l>x</l></rdg><rdg><l>y</l></rdg></app></lg>'
    result = parse_tei(tei(body), "BG")
    assert [p.padas for p in result.passages] == [["अ"]]
    assert [issue.code for issue in result.issues] == ["check_text"]
    assert result.issues[0].text == "अ"


def test_tei_a_group_without_a_name_shows_all_its_text() -> None:
    """N5, m3: the issue shows all the lines."""
    result = parse_tei(tei("<lg><l>अ ब</l><l>क</l></lg>"), "BG")
    assert [(i.code, i.text) for i in result.issues] == [("no_reference", "अ ब क")]


def test_tei_deep_nesting_is_read_with_a_linear_cost() -> None:
    """M5, N7, m8: each text is stored one time, in the open node only.

    The test counts the work and does not use a clock. Each node holds only its own text and its
    child nodes, so the quantity of items in the tree is linear in the depth.
    """
    depth = 3000
    body = '<lg n="1.2"><l>' + "<hi>" * depth + "अ" + "</hi>" * depth + "</l></lg>"
    nodes = _read_tree(tei(body))
    assert sum(len(node.parts) for node in nodes) <= 2 * len(nodes)
    result = parse_tei(tei(body), "BG")
    assert result.issues == []
    assert result.passages[0].padas == ["अ"]


def test_tei_node_has_no_children_list() -> None:
    """m7: the node keeps its child nodes only in `parts`."""
    assert not hasattr(_read_tree(tei("<p>x</p>"))[-1], "children")


def test_tei_reading_in_a_line_is_not_a_pada_text() -> None:
    """I1: only the lemma is used."""
    body = '<lg n="1.2"><l>क <app><lem>ख</lem><rdg>ग</rdg></app> घ</l></lg>'
    result = parse_tei(tei(body), "BG")
    assert [p.padas for p in result.passages] == [["क ख घ"]]
    assert [(i.code, i.text) for i in result.issues] == [("check_text", "क ख घ")]


@pytest.mark.parametrize("name", ["1.2", "3.4"])
def test_tei_group_in_a_reading_is_not_a_verse(name: str) -> None:
    """I1: a group in a reading does not replace the lemma and is not a verse."""
    body = f'<lg n="1.2"><app><rdg><lg n="{name}"><l>x</l></lg></rdg><lem><l>अ</l></lem></app></lg>'
    result = parse_tei(tei(body), "BG")
    assert [(p.ref, p.padas) for p in result.passages] == [("BG 1.2", ["अ"])]
    assert {i.code for i in result.issues} == {"check_text"}
    assert any("x" in i.text for i in result.issues)


def test_tei_group_in_a_reading_outside_a_group_is_an_issue() -> None:
    body = '<app><lem>अ</lem><rdg><lg n="3.4"><l>x</l></lg></rdg></app>'
    result = parse_tei(tei(body), "BG")
    assert result.passages == []
    assert any(i.code == "check_text" and "x" in i.text for i in result.issues)


def test_tei_note_and_choice_in_a_line() -> None:
    """m1: a note is not a pada text. A choice uses `corr`. Each one gives `check_text`."""
    note = parse_tei(tei('<lg n="1.2"><l>क<note>see ms B</note> ख</l></lg>'), "BG")
    assert [p.padas for p in note.passages] == [["क ख"]]
    assert [i.code for i in note.issues] == ["check_text"]
    choice = parse_tei(
        tei('<lg n="1.2"><l>क <choice><sic>ख</sic><corr>ग</corr></choice></l></lg>'), "BG"
    )
    assert [p.padas for p in choice.passages] == [["क ग"]]
    assert [i.code for i in choice.issues] == ["check_text"]


def test_tei_text_in_the_body_outside_the_groups_is_an_issue() -> None:
    """m2, P24."""
    result = parse_tei(tei('<p>prose</p><head>Title</head><lg n="1.2"><l>अ</l></lg>'), "BG")
    assert [p.ref for p in result.passages] == ["BG 1.2"]
    assert [(i.code, i.text) for i in result.issues] == [
        ("stray_line", "prose"),
        ("stray_line", "Title"),
    ]


def test_tei_header_text_is_not_an_issue() -> None:
    xml = (
        '<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc><title>T</title>'
        '</fileDesc></teiHeader><text><body><lg n="1.2"><l>अ</l></lg></body></text></TEI>'
    )
    assert parse_tei(xml.encode(), "BG").issues == []


def test_tei_issues_show_all_the_text_that_was_not_used() -> None:
    """m3."""
    group = '<lg n="{}"><l>अ</l><l>ब</l>loose</lg>'
    bad = parse_tei(tei(group.format("1.2.3")), "BG")
    assert [i.code for i in bad.issues] == ["bad_reference"]
    for text in ("1.2.3", "अ", "ब", "loose"):
        assert text in bad.issues[0].text
    nameless = parse_tei(tei("<lg><l>अ</l><l>ब</l>loose</lg>"), "BG")
    assert [i.code for i in nameless.issues] == ["no_reference"]
    for text in ("अ", "ब", "loose"):
        assert text in nameless.issues[0].text
    empty = parse_tei(tei('<lg n="1.2"><l>२</l><l>३</l>loose</lg>'), "BG")
    assert empty.passages == []
    for text in ("1.2", "२", "३", "loose"):
        assert text in " ".join(i.text for i in empty.issues)


def test_tei_a_line_with_only_a_digit_is_an_issue() -> None:
    """m4."""
    result = parse_tei(tei('<lg n="1.2"><l>२</l><l>अ</l></lg>'), "BG")
    assert [p.padas for p in result.passages] == [["अ"]]
    assert [(i.code, i.text) for i in result.issues] == [("check_text", "२")]
    only = parse_tei(tei('<lg n="1.2"><l>२</l></lg>'), "BG")
    assert only.passages == []
    assert {i.code for i in only.issues} <= {"check_text", "empty_verse"} and only.issues


@pytest.mark.parametrize(
    "text",
    [
        "क ॥ गीता २.४७ ॥\nख ॥ २.४८ ॥\n",
        "क ॥ गीता 2.47 ॥\nख ॥ २.४८ ॥\n",
        "क ।। गीता २.४७ ।।\nख ।। २.४८ ।।\n",
        "॥ अध्याय २ ॥\nख ॥ २.१ ॥\n",
    ],
)
def test_plain_a_digit_between_two_marks_is_an_issue(text: str) -> None:
    """I2, N6, P23: the text stays unchanged and a person decides."""
    result = parse_plain(text, "BG")
    assert [i.code for i in result.issues] == ["check_text"]
    assert len(result.passages) == 1
    assert letters(" ".join(result.passages[0].padas)) in letters(text)


def test_plain_two_marks_without_a_digit_are_not_an_issue() -> None:
    result = parse_plain("क ॥ ख ॥ ग ॥ १.१ ॥\n", "BG")
    assert result.issues == []


def test_plain_a_part_without_letters_is_an_issue() -> None:
    """M2: a part that has a digit, but no letter, is not lost without an issue."""
    result = parse_plain("अ । २ । ब ॥ १.१ ॥\n", "BG")
    assert result.passages[0].padas == ["अ ।", "ब"]
    assert codes(result) == [(1, "check_text")]
    assert "२" in result.issues[0].text


def test_plain_a_lone_danda_is_not_an_issue() -> None:
    result = parse_plain("अ । । ब ॥ १.१ ॥\n", "BG")
    assert result.issues == []


def test_duplicate_ref_issue_shows_the_dropped_text() -> None:
    """M3."""
    result = parse_plain("अ ॥ १.१ ॥\nब क ॥ 1.1 ॥\n", "BG")
    assert result.issues[0].text == "BG 1.1 ब क"


def test_plain_a_very_long_number_is_an_issue() -> None:
    """M4: int() of a long number must not raise an error."""
    result = parse_plain(f"अ ॥ 1.{'9' * 5000} ॥\nब ॥ १.२ ॥\n", "BG")
    assert [p.ref for p in result.passages] == ["BG 1.2"]
    assert codes(result) == [(1, "bad_reference")]


def test_tei_a_very_long_number_is_an_issue() -> None:
    result = parse_tei(tei(f'<lg n="1.{"9" * 5000}"><l>अ</l></lg>'), "BG")
    assert result.passages == []
    assert [issue.code for issue in result.issues] == ["bad_reference"]


def test_line_numbers_use_only_the_new_line_characters() -> None:
    """M6: a form feed or U+2028 is not a line end, so the numbers are the same as in an editor."""
    result = parse_plain("अ ॥ १.१ ॥\r\nक\x0cख\u2028ग\rघ\n", "BG")
    assert codes(result) == [(2, "no_reference"), (3, "no_reference")]
    pages = parse_pdf_text(["अ ॥ १.१ ॥\nक\x0cख\nग"], "BG")
    assert [(i.line, i.code) for i in pages.issues] == [(2, "no_reference"), (3, "no_reference")]


@pytest.mark.parametrize(
    "text",
    ["॥" + " " * 15_000 + "क", "॥ १" + " " * 15_000 + "क", "॥ " + "क१" * 7_500 + " ॥ १.१ ॥"],
    ids=["spaces", "spaces after a digit", "digits in the text"],
)
def test_plain_a_long_line_is_read_with_a_linear_cost(text: str) -> None:
    """Measure the processor time, because it does not change with the load of the machine."""
    start = time.process_time()
    parse_plain(text, "BG")
    assert time.process_time() - start < 0.5


def test_plain_spaces_in_a_marker_do_not_change_the_result() -> None:
    """The space characters before the last mark are a part of the marker."""
    result = parse_plain("क ॥ \u00a0 १.२ \u00a0 ॥\nख ॥ १.३", "BG")
    assert [(p.ref, p.padas) for p in result.passages] == [("BG 1.2", ["क"])]
    assert [(i.code, i.text) for i in result.issues] == [("bad_reference", "ख ॥ १.३")]


@pytest.mark.parametrize("line", ["<l><note>x</note></l>", "<l>॥<sic>x</sic></l>"])
def test_tei_line_with_only_a_note_or_sic_is_an_issue(line: str) -> None:
    result = parse_tei(tei(f'<lg n="1.2"><l>अ</l>{line}</lg>'), "BG")
    assert [p.padas for p in result.passages] == [["अ"]]
    assert [issue.code for issue in result.issues] == ["check_text"]
    assert "x" in result.issues[0].text


def test_tei_choice_uses_orig_and_not_reg() -> None:
    body = '<lg n="1.2"><l>अ <choice><orig>ब</orig><reg>क</reg></choice></l></lg>'
    result = parse_tei(tei(body), "BG")
    assert [p.padas for p in result.passages] == [["अ ब"]]
    assert [issue.code for issue in result.issues] == ["check_text"]


def test_tei_reg_without_orig_stays() -> None:
    result = parse_tei(tei('<lg n="1.2"><l><choice><reg>क</reg></choice></l></lg>'), "BG")
    assert [p.padas for p in result.passages] == [["क"]]
    assert result.issues == []


@pytest.mark.parametrize(
    "lines",
    ["<l>अ <del>ब</del></l>", "<l>अ</l><del><l>ब</l></del>", "<l>अ</l><l><del>ब</del></l>"],
)
def test_tei_deleted_text_is_not_in_the_verse(lines: str) -> None:
    result = parse_tei(tei(f'<lg n="1.2">{lines}</lg>'), "BG")
    assert [p.padas for p in result.passages] == [["अ"]]
    assert [issue.code for issue in result.issues] == ["check_text"]


@pytest.mark.parametrize("name", ["add", "unclear"])
@pytest.mark.parametrize("shape", ["<l>अ <{0}>ब</{0}></l>", "<{0}><l>अ ब</l></{0}>"])
def test_tei_added_or_unclear_text_stays_and_is_an_issue(name: str, shape: str) -> None:
    result = parse_tei(tei(f'<lg n="1.2">{shape.format(name)}</lg>'), "BG")
    assert [p.padas for p in result.passages] == [["अ ब"]]
    assert [issue.code for issue in result.issues] == ["check_text"]


def test_tei_a_deleted_group_is_not_a_verse() -> None:
    result = parse_tei(tei('<del><lg n="1.2"><l>अ</l></lg></del>'), "BG")
    assert result.passages == []
    assert [issue.code for issue in result.issues] == ["check_text"]


@pytest.mark.parametrize(
    "pages",
    [
        # The verse 1.2 starts after the page with no text. Its start can be on that page.
        ["अ ॥ १.१ ॥", "", "क ॥ १.२ ॥\nख ॥ १.३ ॥"],
        # The verse 1.2 starts before the page with no text and ends after it.
        ["अ ॥ १.१ ॥\nग", "", "क ॥ १.२ ॥\nख ॥ १.३ ॥"],
    ],
    ids=["starts-after", "across"],
)
def test_pdf_a_verse_at_a_page_with_no_text_is_an_issue(pages: list[str]) -> None:
    result = parse_pdf_text(pages, "BG", ocr_pages=[2])
    assert [p.ref for p in result.passages] == ["BG 1.1", "BG 1.2", "BG 1.3"]
    assert [issue.code for issue in result.issues] == ["check_text"]
    assert "अ" not in result.issues[0].text


def test_pdf_an_empty_page_with_a_text_layer_is_not_an_issue() -> None:
    result = parse_pdf_text(["अ ॥ १.१ ॥", "", "क ॥ १.२ ॥"], "BG")
    assert result.issues == []
