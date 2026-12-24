import logging
import time

import pytest

from app.modules.llm.guards import guard_source_text

VERSE = "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन। मा कर्मफलहेतुर्भूर्मा ते सङ्गोऽस्त्वकर्मणि॥"
VERSE_IAST = (
    "karmaṇy evādhikāras te mā phaleṣu kadācana | "
    "mā karma-phala-hetur bhūr mā te saṅgo 'stv akarmaṇi ||"
)
SECOND = "योगस्थः कुरु कर्माणि सङ्गं त्यक्त्वा धनञ्जय।"


def test_guard_keeps_exact_verse():
    for text in (
        f"The verse says: {VERSE}",
        "The first line is “कर्मण्येवाधिकारस्ते मा फलेषु कदाचन” and it is clear.",
        f"{VERSE}२-४७॥\n{SECOND}",
        f"In IAST: {VERSE_IAST}",
    ):
        result = guard_source_text(text, [VERSE, SECOND])
        assert result.removed == []
        assert result.text == text


def test_guard_removes_changed_verse(caplog):
    changed = VERSE.replace("मा फलेषु", "मी फलेषु")
    with caplog.at_level(logging.WARNING):
        result = guard_source_text(f"The verse says: {changed} Do your work.", [VERSE])
    assert len(result.removed) == 1
    assert "फलेषु" not in result.text
    assert result.text.startswith("The verse says: ")
    assert result.text.endswith(" Do your work.")
    assert "llm.guard_removed" in caplog.text
    # The log has the length and the hash only.
    assert "फलेषु" not in caplog.text


def test_guard_removes_a_verse_that_is_not_allowed():
    result = guard_source_text(f"See {SECOND} now.", [VERSE])
    assert result.removed
    assert "योगस्थः" not in result.text
    assert guard_source_text(f"See {SECOND} now.", []).removed


def test_guard_keeps_one_word():
    text = "The word कर्म means action."
    assert guard_source_text(text, []).text == text


def test_guard_removes_iast_verse():
    changed = VERSE_IAST.replace("phaleṣu", "phaleṣū")
    result = guard_source_text(f"The verse says: {changed} This is the text.", [VERSE])
    assert result.removed
    assert "phale" not in result.text
    assert "This is the text." in result.text


def test_guard_removes_a_short_iast_line_that_is_near_a_verse():
    stored = "समत्वं योग उच्यते"
    assert guard_source_text("He says samatvaṁ yoga ucyate here.", [stored]).removed == []
    result = guard_source_text("He says samatvaṁ yogam ucyate here.", [stored])
    assert result.removed


def test_guard_keeps_english_text_with_iast_terms():
    text = "The idea of niṣkāma karma yoga is that Kṛṣṇa asks Arjuna to act without desire."
    result = guard_source_text(text, [VERSE])
    assert result.removed == []
    assert result.text == text


def test_guard_keeps_hindi_explanation():
    text = (
        "इस श्लोक का अर्थ है कि आपका अधिकार केवल कर्म करने में है, फल में नहीं।\n"
        "इसलिए फल की चिंता किए बिना अपना कर्तव्य करें। निष्काम कर्मयोग का सिद्धांत यही है।\n"
        f"गीता कहती है कि {VERSE}"
    )
    result = guard_source_text(text, [VERSE])
    assert result.removed == []
    assert result.text == text


def test_guard_checks_a_quoted_run_in_a_hindi_answer():
    text = "गीता में लिखा है “धर्मो रक्षति रक्षितः” और यह सही है।"
    result = guard_source_text(text, [VERSE])
    assert result.removed == ["धर्मो रक्षति रक्षितः"]
    assert result.text == "गीता में लिखा है “” और यह सही है।"


def test_guard_checks_a_marked_verse_in_a_hindi_answer():
    result = guard_source_text("श्लोक यह है:\nधर्मो रक्षति रक्षितः॥", [VERSE])
    assert result.removed == ["धर्मो रक्षति रक्षितः"]


def test_guard_removes_a_near_verse_in_a_hindi_answer():
    changed = "कर्मण्येवाधिकारस्ते मा फलेषु कदाचित्"
    result = guard_source_text(f"गीता कहती है कि {changed}", [VERSE])
    assert result.removed == [changed]
    assert result.text == "गीता कहती है कि "


HALF = "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन"
IAST_HALF = "karmaṇy evādhikāras te mā phaleṣu kadācana"


@pytest.mark.parametrize(
    "text",
    [
        f"Krishna declares {IAST_HALF} to Arjuna.",
        f"The Gita states {IAST_HALF} clearly.",
        f"The verse says: {IAST_HALF} | Krishna teaches this.",
        f"श्रीकृष्ण ने कहा {VERSE}",
        f"श्रीकृष्ण ने कहा {HALF}",
        f"{VERSE} अर्थात कर्म करें",
        f"{HALF} अर्थात कर्म करें",
        f"कृष्ण बताते {VERSE}",
        f"कृष्ण बताते {HALF}",
        f"{VERSE} इसलिए निरंतर कर्तव्य निभाएं",
        "Scholars like Śaṅkara interpret Bhagavān differently.",
        "Śrī Kṛṣṇa instructs Arjuna about niṣkāma karma.",
        "Many commentators such as Rāmānuja emphasize Nārāyaṇa devotion strongly.",
    ],
)
def test_guard_keeps_an_exact_quote_with_words_next_to_it(text):
    result = guard_source_text(text, [VERSE])
    assert result.removed == []
    assert result.text == text


@pytest.mark.parametrize(
    "before, after",
    [
        ("The verse says: ", ""),
        ("Krishna declares ", " to Arjuna."),
        ("श्रीकृष्ण ने कहा ", " अर्थात कर्म करें"),
        ("कृष्ण बताते ", ""),
        (f"{SECOND} ", ""),
        ("", " मा कर्मफलहेतुर्भूर्मा"),
    ],
)
@pytest.mark.parametrize(
    "changed, bad",
    [
        (HALF.replace("मा फलेषु", "मी फलेषु"), "मी फलेषु"),
        (HALF.replace("फलेषु", "फलेषू"), "फलेषू"),
        (HALF.replace("कदाचन", "कदाचित्"), "कदाचित्"),
        (HALF.replace("कर्मण्येवा", "कर्मण्येवे"), "कर्मण्येवे"),
    ],
)
def test_guard_removes_a_changed_verse_next_to_other_words(before, after, changed, bad):
    result = guard_source_text(f"{before}{changed}{after}", [VERSE, SECOND])
    assert result.removed
    assert bad not in result.text


@pytest.mark.parametrize(
    "before, after",
    [
        ("The verse says: ", ""),
        ("Krishna declares ", " to Arjuna."),
        ("The Gita states ", " clearly."),
        ("", " | Krishna teaches this."),
        ("", " mā karma-phala-hetur bhūr"),
        ("mā karma-phala-hetur bhūr ", ""),
    ],
)
@pytest.mark.parametrize(
    "changed, bad",
    [
        (IAST_HALF.replace("phaleṣu", "phaleṣū"), "phaleṣū"),
        (IAST_HALF.replace("mā", "mī"), "mī"),
        (IAST_HALF.replace("kadācana", "kadācit"), "kadācit"),
        (IAST_HALF.replace("phaleṣu kadācana", "phaleṣu sarvadā"), "sarvadā"),
    ],
)
def test_guard_removes_a_changed_iast_verse_next_to_other_words(before, after, changed, bad):
    result = guard_source_text(f"{before}{changed}{after}", [VERSE])
    assert result.removed
    assert bad not in result.text


@pytest.mark.parametrize(
    "piece",
    [f"{VERSE} ", f"{IAST_HALF} to Arjuna. ", "कर्म ज्ञान ", "Śaṅkara Bhagavān ", "“कर्म ", "a "],
)
def test_guard_is_fast_for_a_long_text(piece):
    text = (piece * 10_000)[:10_000]
    start = time.process_time()
    guard_source_text(text, [VERSE, SECOND] * 10)
    assert time.process_time() - start < 1
