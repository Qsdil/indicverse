import pytest

from app.modules.register.models import Source
from app.modules.search.reference import (
    ParsedRef,
    find_references,
    parse_reference,
    remove_reference,
    strip_reference,
)

ALIASES = ["BG", "Gita", "Bhagavad Gita", "गीता", "भगवद्गीता"]


@pytest.fixture
def source(db):
    row = Source(code="BG", title_en="Bhagavad Gita", aliases=ALIASES, period="ancient")
    row.area = "gita_yoga"
    db.add(row)
    db.flush()
    return row


@pytest.mark.parametrize(
    "text",
    [
        "BG 2.47",
        "Gita 2:47",
        "गीता २.४७",
        "Bhagavad Gita chapter 2 verse 47",
        "bg 2,47",
        "BG 2-47",
        "BG 2/47",
        "BG 2 47",
        "  BG 2.47 ।",
        "BG 2.47.",
        "भगवद्गीता अध्याय २ श्लोक ४७",
    ],
)
def test_parse_reference_variants(db, source, text):
    assert parse_reference(db, text) == ParsedRef("BG", 2, 47)


@pytest.mark.parametrize(
    "text",
    [
        "karma yoga is good",
        "",
        "BG",
        "BG 2",
        "BG 0.5",
        "BG 2.1000",
        "Unknown 2.47",
        "In BG 2.47 the text says that we act",
        "कर्मण्येवाधिकारस्ते मा फलेषु 2 47",
    ],
)
def test_parse_reference_none(db, source, text):
    assert parse_reference(db, text) is None


def test_longest_alias_wins(db, source):
    other = Source(code="GX", title_en="Gita X", aliases=["Gita"], period="ancient")
    other.area = "gita_yoga"
    db.add(other)
    db.flush()
    assert parse_reference(db, "Bhagavad Gita 2.47") == ParsedRef("BG", 2, 47)


@pytest.mark.parametrize(
    ("text", "rest"),
    [
        ("rāmo gacchati (BG 2.47)", "rāmo gacchati"),
        ("rAmo gacchati BG 2.47", "rAmo gacchati"),
        ("He acts — Bhagavad Gita 2.47", "He acts"),
        ("He acts (Bhagavad-Gita, chapter 2, verse 47).", "He acts"),
        ("He acts [B.G. 2:47-48]", "He acts"),
        ("रामो गच्छति (गीता 2.47)", "रामो गच्छति"),
        ("रामो गच्छति - श्रीमद्भगवद्गीता २.४७", "रामो गच्छति"),
        ("रामः - श्रीमद् भगवद्गीता अध्याय २ श्लोक ४७", "रामः"),
        ("BG 2.47: rāmo gacchati", "rāmo gacchati"),
        ("(गीता २.४७) रामो गच्छति", "रामो गच्छति"),
        # A reference in quotation marks (m99).
        ("rāmo gacchati 'BG 2.47'", "rāmo gacchati"),
        ("rāmo gacchati (‘BG 2.47’)", "rāmo gacchati"),
        ("‘rāmo gacchati’ ‘BG 2.47’", "‘rāmo gacchati’"),
        ("‘rāmo gacchati BG 2.47’", "‘rāmo gacchati’"),
        ("'BG 2.47' rāmo gacchati", "rāmo gacchati"),
        ("'BG 2.47': rāmo gacchati", "rāmo gacchati"),
        ("'BG 2.47 rāmo gacchati'", "'rāmo gacchati'"),
        ("BG 2.47 'vyaktamadhyāni", "'vyaktamadhyāni"),  # an avagraha stays
        ("rāmo gacchati *BG 2.47* 🙏", "rāmo gacchati"),
        # Only the reference goes. The colon and the danda can have a meaning.
        ("राम: ॥ BG 2.47", "राम: ॥"),
        # These texts have no reference at an end.
        ("rāmo gacchati", "rāmo gacchati"),
        ("rāmo gacchati 2.47", "rāmo gacchati 2.47"),
        ("rāmo gacchati BG", "rāmo gacchati BG"),
        ("rāmo gacchati BG 2", "rāmo gacchati BG 2"),
        ("rāmo gacchati Ramayana 2.47", "rāmo gacchati Ramayana 2.47"),
        ("रामो संगीता 2.47", "रामो संगीता 2.47"),
        ("rāmo BG 2.47 gacchati", "rāmo BG 2.47 gacchati"),
        ("रामो गच्छति BG 2.47 न", "रामो गच्छति BG 2.47 न"),
        # A reference alone stays as it is.
        ("BG 2.47", "BG 2.47"),
        ("(Bhagavad Gita 2.47)", "(Bhagavad Gita 2.47)"),
    ],
)
def test_remove_reference(db, source, text, rest):
    assert remove_reference(db, text) == rest


@pytest.mark.parametrize(
    ("text", "labels"),
    [
        ("rāmo gacchati (bg 2:47)", ["BG 2.47"]),
        ("rāmo gacchati - गीता २.४७", ["BG 2.47"]),
        ("Gita chapter 2 verse 47: rāmo gacchati", ["BG 2.47"]),
        ("rāmo gacchati BG 2.47-48", ["BG 2.47-48"]),
        ("rāmo gacchati BG 2.47-2.48", ["BG 2.47-48"]),
        ("BG 2.46 rāmo gacchati BG 2.47", ["BG 2.47", "BG 2.46"]),
        ("rāmo gacchati", []),
        ("rāmo gacchati 2.47", []),
    ],
)
def test_strip_reference_gives_the_typed_references(db, source, text, labels):
    assert [ref.label for ref in strip_reference(db, text)[1]] == labels


@pytest.mark.parametrize(
    ("text", "inside"),
    [
        ("BG 2.46-48", True),
        ("BG 2.47", True),
        ("BG 2.48-50", False),
        ("BG 3.47", False),
        ("BG 1.1-3.1", True),
    ],
)
def test_a_typed_range_includes_its_verses(db, source, text, inside):
    typed = strip_reference(db, f"rāmo gacchati {text}")[1][0]
    assert typed.includes("BG", 2, 47) is inside
    assert typed.includes("RV", 2, 47) is False


def test_find_references_gives_each_place(db, source):
    text = "rāmo (BG 2.47) gacchati\nगीता २.४८: na 3.5 saṃgītā 2.49"
    assert [text[start:end] for start, end, _ in find_references(db, text)] == [
        "(BG 2.47)",
        "गीता २.४८:",
    ]
