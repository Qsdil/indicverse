import json
import unicodedata
from pathlib import Path

import pytest

from app.modules.search.letters import is_part, is_word_part

SAMPLE = Path(__file__).resolve().parents[2] / "seed" / "gita_sample.json"


@pytest.mark.parametrize(
    ("user", "stored"),
    [
        ("कर्मण्येवाधि कारस्ते माफलेषु", "कर्मण्येवाधिकारस्ते मा फलेषु"),  # spaces
        ("मा फलेषु ॥२.४७॥", "मा फलेषु कदाचन ।"),  # marks and numbers
        ("संगं सञ्जायते", "सङ्गं संजायते"),  # a class nasal and an anusvara
        ("sango", "सङ्गो"),  # a Latin spelling of the class nasal
        ("sañjāyate dhananjaya", "संजायते धनंजय"),
        ("sansAra", "संसार"),
        ("किम् अकर्म", "किमकर्म"),  # a final m before a vowel
        ("रामं", "रामम्"),
        ("saṃnyāsaḥ", "सन्न्यासः"),
        ("तान्तु", "तान् तु"),
        ("तान्तु", "तां तु"),  # the joined spelling is correct for the two texts
        ("तान्", "तान् तु"),  # the end of a part quote has the rule of the stored text
        ("भोगान्", "भोगान् रुधिर"),
        ("so 'pi", "सोऽपि"),
        ("so ’pi", "सोऽपि"),
        ("so ‘pi", "सोऽपि"),
        ("so'pi", "सो ऽपि"),
        ("‘रामो गच्छति’", "रामो गच्छति"),  # quotation marks are not an avagraha
        ("'स्त्वकर्मणि", "ऽस्त्वकर्मणि"),
        ("राम: पठति", "रामः पठति"),  # a colon in place of a visarga
        ("राम\u200d: पठति", "रामः पठति"),
        ("“राम”: पठति", "रामः पठति"),
        ("“राम उवाच”: मा", "राम उवाच मा"),
        ("राम उवाच: मा", "राम उवाच मा"),  # a colon as punctuation
        ("राम उवाच : मा", "राम उवाच मा"),
        ("श्रीभगवानुवाच: मा", "श्रीभगवानुवाच मा"),
        ("राम पठति:।", "राम पठति ।"),  # a colon immediately before a danda
        ("पठति राम:।", "पठति रामः ।"),  # the two readings are possible before a danda
        ("पठति राम: ॥", "पठति रामः ॥"),
        ("॥२:४७॥ राम", "राम"),  # a colon in a number
        ("ahaṁ te", "अहं ते"),  # the only diacritic is a dot above m
        ("tad-hitaM", "तद्हितं"),  # the hyphen does not join "d" and "h"
        ("Karma-Phala", "कर्मफल"),
        ("Karmaṇy Evādhikāras", "कर्मण्येवाधिकारस्"),
        ("Karmaphala", "कर्मफल"),  # a capital at the start of a sentence
        ("सङ्‌गो", "सङ्गो"),  # a joiner
        ("RĀMAṂ TAṆḌULAḤ", "रामं तण्डुलः"),  # the case of IAST has no meaning
        ("agnimīḻe", "अग्निमीळे"),  # the Vedic l
        ("mILhuSe", "मीळ्हुषे"),
    ],
)
def test_the_same_words_are_a_part(user, stored):
    assert is_part(user, stored)


@pytest.mark.parametrize(
    ("user", "stored"),
    [
        ("व्यक्तोऽयम्", "अव्यक्तोऽयम् अचिन्त्यः"),  # starts in a word
        ("अचिन्त्यः अव्यक्तो", "अचिन्त्यः अव्यक्तोऽयम्"),  # ends in a word
        ("सङ्गो स्त्वकर्मणि", "सङ्गोऽस्त्वकर्मणि"),  # the avagraha is missing
        ("सङ्गोऽस्त्वकर्मणि", "सङ्गो स्त्वकर्मणि"),  # the avagraha is added
        ("राम पठति", "रामः पठति"),  # visarga
        ("काम्यानि", "कान्यानि"),  # m and n before y
        ("तान् तु", "तां तु"),  # final n and final m before a dental
        ("तान् गच्छ", "तां गच्छ"),
        ("तान्गच्छ", "तां गच्छ"),
        ("इळा", "इला"),
        ("इळा", "इआ"),  # a letter that the search key removes
        ("Kalu nAma", "खलु नाम"),  # K is not a letter of Harvard-Kyoto
        ("kawu", "कटु"),  # w is not a letter of Harvard-Kyoto
        ("Agata", "अगत"),  # a long vowel at the start of a Harvard-Kyoto word
        ("रामो not गच्छति", "रामो गच्छति"),  # a word in a different script
        ("", "रामो गच्छति"),
        ("na रामो गच्छति", "रामो गच्छति"),  # a word in a different script at an end
        ("रामो गच्छति இல்லை", "रामो गच्छति"),
        ("rāmo gacchati нет", "रामो गच्छति"),
        ("rAmo gacchati xxq", "रामो गच्छति"),
        ("रामो गच्छति (BG 2.47)", "रामो गच्छति"),  # only remove_reference knows a source
        ("राम: पठति", "राम पठति"),  # a colon after a word is a visarga
        ("राम : पठति", "राम पठति"),
        ("राम： पठति", "राम पठति"),  # a wide colon
        ("पठति राम:", "पठति राम"),
        ("राम\u200d: पठति", "राम पठति"),  # a colon after a joiner
        ("राम\u200c: पठति", "राम पठति"),
        ("“राम”: पठति", "राम पठति"),  # a colon after a closing quotation mark
        ("राम\ufe55 पठति", "राम पठति"),  # characters that look the same as a colon
        ("राम\ufe13 पठति", "राम पठति"),
        ("राम\u205a पठति", "राम पठति"),
        ("राम पठति: ।", "राम पठति ।"),  # the colon is not immediately before the danda
        ("tad-hitaM", "तधितं"),
        ("'vyaktamadhyāni bhārata", "व्यक्तमध्यानि भारत"),  # no closing quotation mark
        ("'व्यक्तमध्यानि भारत", "व्यक्तमध्यानि भारत"),
        ("`व्यक्तमध्यानि भारत", "व्यक्तमध्यानि भारत"),
        ("व्यक्तमध्यानि भारत'", "व्यक्तमध्यानि भारत"),
        ("कॅर्म", "कर्म"),  # a vowel sign that SLP1 does not have
        ("rāv̇aṇa", "रावण"),
        ("परण्तप", "परन्तप"),  # a nasal of a different class
        ("prāpnuvaṅti", "प्राप्नुवन्ति"),
        ("सर्वांपार्थ", "सर्वान्पार्थ"),  # a final n is not an anusvara
        ("सर्वाङ्गच्छ", "सर्वान्गच्छ"),
        ("सन्गं", "सङ्गं"),  # Devanagari shows the class of the nasal
        ("sanpad", "संपद्"),
        ("daurbaLyaM", "दौर्बल्यं"),  # L is a letter of Harvard-Kyoto
        ("श््री", "श्री"),  # a sign with no consonant before it
        ("य ेनं", "य एनं"),
    ],
)
def test_different_words_are_not_a_part(user, stored):
    assert not is_part(user, stored)


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_the_unicode_form_does_not_count(form):
    user = unicodedata.normalize(form, "karmaṇy evādhikāras te mā phaleṣu")
    assert is_part(user, "कर्मण्येवाधिकारस्ते मा फलेषु")


def test_each_part_of_each_sample_verse_is_a_part():
    passages = json.loads(SAMPLE.read_text(encoding="utf-8"))["passages"]
    for passage in passages:
        verse = " ".join(passage["padas"])
        words = verse.split()
        for start in range(0, len(words), 3):
            for end in range(start + 1, len(words) + 1):
                if words[end - 1] not in "।॥":
                    assert is_part(" ".join(words[start:end]), verse), (passage["ref"], start, end)


@pytest.mark.parametrize(
    ("user", "stored", "expected"),
    [
        ("Able to act, the self", "He is able to act; the Self acts", True),
        ("able to act", "He is unable to act", False),
        ("attachment to in action", "no attachment to inaction", False),
        ("God is now here", "God is nowhere", False),
        ("the act", "the action", False),
        ("self control", "self-control is good", True),
        ("कर्म योग", "कर्म\u200c योग।", True),
        ("", "He acts", False),
    ],
)
def test_word_part(user, stored, expected):
    assert is_word_part(user, stored) is expected
