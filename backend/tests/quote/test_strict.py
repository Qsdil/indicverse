"""The attack tables of the Task 16 review. Only the same letters and words give "found"."""

import json
import time
import unicodedata
from pathlib import Path

import pytest
from indic_transliteration import sanscript

from app.modules.quote.service import check_quote
from app.modules.search.embed import FakeEmbedder
from app.modules.search.letters import user_readings
from app.modules.search.reference import remove_reference

SAMPLE = Path(__file__).resolve().parents[2] / "seed" / "gita_sample.json"
DATA = json.loads(SAMPLE.read_text(encoding="utf-8"))
VERSES = {p["ref"]: p["padas"] for p in DATA["passages"]}
ENGLISH = {t["ref"]: t["text"] for t in DATA["translations"]}["BG 2.47"]

P = "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन"
VERSE = " ".join(VERSES["BG 2.47"])
IAST = (
    "karmaṇy evādhikāras te mā phaleṣu kadācana mā karmaphalahetur bhūr mā te saṅgo 'stv akarmaṇi"
)
HK = sanscript.transliterate(IAST, sanscript.IAST, sanscript.HK)
BG_2_48 = "योगस्थः कुरु कर्माणि सङ्गं त्यक्त्वा धनंजय"


def _exchange(text: str, first: int) -> str:
    words = text.split()
    words[first], words[first + 1] = words[first + 1], words[first]
    return " ".join(words)


@pytest.mark.parametrize(
    ("ref", "value"),
    [
        ("BG 2.47", "na " + P),
        ("BG 2.47", P + " sarvadā karmaphalahetur bhava"),
        ("BG 2.47", P + " You must always desire the fruits of your action"),
        ("BG 2.47", P + " இல்லை"),
        ("BG 2.47", IAST + " нет"),
        ("BG 2.47", HK + " xxq"),
        ("BG 2.48", BG_2_48 + ":"),
        ("BG 2.48", BG_2_48 + "\u200d:"),  # m98
        ("BG 2.48", BG_2_48 + "\u200c:"),
        ("BG 2.48", f"“{BG_2_48}”:"),
        ("BG 2.48", BG_2_48 + "\ufe55"),
        ("BG 2.48", BG_2_48 + "\ufe13"),
        ("BG 2.48", BG_2_48 + "\u205a"),
        ("BG 2.55", "प्रजहाति यदा कामान्सर्वान्पार्थ: मनोगतान्"),
        ("BG 2.28", "'vyaktamadhyāni bhārata"),
        ("BG 2.28", "'व्यक्तमध्यानि भारत"),
        ("BG 2.47", P.replace("मा", "not मा")),
        ("BG 2.48", BG_2_48.replace("ः", "", 1)),
        ("BG 2.47", P.replace("मा", "माः")),
        ("BG 2.47", _exchange(P, 1)),
        ("BG 2.47", P.replace("मा ", "")),
        ("BG 2.47", P.replace("मा", "मा मा")),
        ("BG 2.47", P.replace("वा", "व")),
        ("BG 2.47", _exchange(ENGLISH, 3)),
        ("BG 2.47", ENGLISH + " not"),
        ("BG 2.47", "not " + ENGLISH),
        ("BG 2.47", ENGLISH + " இல்லை"),
        # A source that the register does not have is not a reference.
        ("BG 2.47", VERSE + " (Ramayana 2.47)"),
        ("BG 2.47", VERSE + " (na BG 2.47)"),
        # Ruling R41: the edition joins "र्भूर्मा", so the part starts in a word.
        ("BG 2.47", "मा ते सङ्गोऽस्त्वकर्मणि"),
    ],
)
def test_a_changed_text_is_a_close_match(sample, ref, value):
    result = check_quote(sample, value, FakeEmbedder())
    assert result.verdict == "close_match"
    if not result.parts:
        assert result.results[0].score < 100
    # With parts, the true part is found, and the other words are not (Ruling R44).
    assert result.parts == [] or {p.verdict for p in result.parts} > {"found"}
    assert result.all_results[0].passage.ref == ref


@pytest.mark.parametrize(
    ("ref", "value"),
    [
        ("BG 2.47", IAST),
        ("BG 2.47", unicodedata.normalize("NFD", IAST)),
        ("BG 2.47", IAST + " (BG 2.47)"),
        ("BG 2.47", HK + " (BG 2.47)"),
        ("BG 2.47", P + " (BG 2.47)"),
        ("BG 2.47", ENGLISH + " (BG 2.47)"),
        ("BG 2.47", IAST + " BG 2.47"),
        ("BG 2.47", HK + " BG 2.47"),
        ("BG 2.47", VERSE + " (गीता 2.47)"),
        ("BG 2.47", IAST + " (गीता 2.47)"),
        ("BG 2.47", VERSE + " - श्रीमद्भगवद्गीता २.४७"),
        ("BG 2.47", ENGLISH + " — Bhagavad Gita 2.47"),
        ("BG 2.47", "BG 2.47: " + IAST),
        ("BG 2.47", f"“{ENGLISH}”"),
        ("BG 2.47", f"‘{ENGLISH}’ (BG 2.47)"),
        ("BG 2.47", f"'{IAST}' — BG 2.47"),
        ("BG 2.47", f"{IAST} ‘BG 2.47’"),  # m99
        ("BG 2.47", f"{P} ('गीता 2.47')"),
        ("BG 2.47", f"‘{IAST} (BG 2.47)’"),
        ("BG 2.47", f"'BG 2.47': {IAST}"),
        ("BG 2.47", f"{P} *BG 2.47* 🙏"),
        ("BG 2.47", VERSE.replace("।", "|").replace("॥", "||")),
        ("BG 2.47", VERSE.replace(" ।", ",").replace(" ॥", "")),
        ("BG 2.48", BG_2_48.replace("नंज", "नञ्ज")),
        ("BG 2.48", BG_2_48.replace("सङ्गं", "सङ्गम्")),
        ("BG 2.2", " ".join(VERSES["BG 2.2"][1:])),
        ("BG 2.2", " ".join(VERSES["BG 2.2"]).replace("वाच", "वाच:", 1)),
        # The typed reference is wrong, but the letters are right. The page shows the true one.
        ("BG 2.47", P + " (BG 12.5)"),
    ],
)
def test_the_same_text_is_found(sample, ref, value):
    result = check_quote(sample, value, FakeEmbedder())
    assert result.verdict == "found"
    best = result.results[0]
    assert (best.passage.ref, best.score) == (ref, 100)
    assert all(token.same for row in best.comparison for token in row.stored + row.user)


def test_the_input_script_does_not_depend_on_the_form_or_the_reference(sample):
    for value in (unicodedata.normalize("NFD", IAST), "ahaṁ te", IAST + " (गीता 2.47)"):
        assert check_quote(sample, value, FakeEmbedder()).input_script == "iast"
    assert check_quote(sample, HK + " (गीता 2.47)", FakeEmbedder()).input_script == "latin"


def test_an_unknown_reference_alone_is_not_a_short_text(sample):
    result = check_quote(sample, "Bhagavad Gita 3.10", FakeEmbedder())
    assert (result.verdict, result.input_too_short) == ("not_found", False)


def _cpu_seconds(session, values: list[str]) -> list[float]:
    """Give the smallest CPU time for each text. The load of the machine does not change it much."""
    times = [[] for _ in values]
    for _ in range(5):
        for value, out in zip(values, times, strict=True):
            start = time.process_time()
            remove_reference(session, value)
            user_readings(value)
            out.append(time.process_time() - start)
    return [min(out) for out in times]


@pytest.mark.parametrize(
    ("first", "mark", "last"), [("a", " ", "b"), ("'", "'", "a"), ("1", " ", "b")]
)
def test_a_long_run_of_marks_is_not_slow(sample, first, mark, last):
    # The route accepts 1000 characters. For a text that is 4 times as long, a permitted pattern
    # needs 16 times the time or less. A slow pattern needs 64 times the time or more.
    short, long = (first + mark * (size - 2) + last for size in (250, 1000))
    short_time, long_time = _cpu_seconds(sample, [short, long])
    assert long_time < 32 * short_time
    # A slow pattern can also be slow for a short text, so the ratio alone is not sufficient.
    assert long_time < 0.5
