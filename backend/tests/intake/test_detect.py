import pytest

from app.modules.intake.detect import classify_text_layer

GOOD = "धर्मक्षेत्रे कुरुक्षेत्रे समवेता युयुत्सवः मामकाः पाण्डवाश्चैव"


@pytest.mark.parametrize(
    "font",
    [
        "ABCDEF+KrutiDev010",
        "Kruti Dev 010",
        "DevLys-020",
        "Chanakya",
        "SHUSHA",
        "Walkman-Chanakya905",
        "APS-DV-Priyanka",
        "shivaji01",
    ],
)
def test_a_legacy_font_name(font):
    assert classify_text_layer(GOOD, ["Helvetica", font]) == "legacy_font"


def test_good_text_is_ok():
    assert classify_text_layer(GOOD, ["Mangal", "Helvetica"]) == "ok"
    # Line breaks and the joiners of Devanagari are not damage.
    assert classify_text_layer("र्\u200dक्\u200cष\r\n\t" * 10, []) == "ok"


@pytest.mark.parametrize("bad", ["\ufffd", "\ue000", "\U000f0000", "\x02", "\x00"])
def test_more_than_five_percent_bad_characters_is_damaged(bad):
    assert classify_text_layer("a" * 95 + bad * 5, []) == "ok"
    assert classify_text_layer("a" * 94 + bad * 6, []) == "damaged"
    assert classify_text_layer(bad * 5, []) == "damaged"


def test_fewer_than_twenty_letters_is_empty():
    assert classify_text_layer("", []) == "empty"
    assert classify_text_layer("a" * 19 + " 1234567890 ...", []) == "empty"
    assert classify_text_layer("a" * 20, []) == "ok"
    # A vowel sign is a mark, not a letter.
    assert classify_text_layer("कि" * 19, []) == "empty"
