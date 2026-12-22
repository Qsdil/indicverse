import json
import unicodedata
from pathlib import Path

from sqlalchemy import select

from app.modules.register.models import Edition, Source
from app.modules.search.normalize import compared_part, detect_script, text_key, to_key
from app.modules.texts.models import Passage
from tests.conftest import login_as, make_user

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"


def test_detect_script():
    assert detect_script("कर्मण्येव") == "devanagari"
    assert detect_script("karmaṇy eva") == "iast"
    assert detect_script("karmanyeva") == "latin"
    assert detect_script(unicodedata.normalize("NFD", "karmaṇy eva")) == "iast"
    assert detect_script("ahaṁ te") == "iast"


def test_same_key_for_three_scripts():
    dev = to_key("कर्मण्येवाधिकारस्ते")
    assert dev
    assert dev == to_key("karmaṇyevādhikāraste") == to_key("karmaNyevAdhikAraste")


def test_key_ignores_punctuation_and_numbers():
    with_marks = to_key("मा ते सङ्गोऽस्त्वकर्मणि ॥२-४७॥")
    assert with_marks == to_key("मा ते सङ्गोस्त्वकर्मणि")


def test_key_unifies_nasals():
    assert to_key("सङ्गो") == to_key("संगो")


def test_key_removes_visarga():
    assert to_key("रामः") == to_key("राम")


def test_key_final_m_and_removes_spaces():
    assert to_key("rāmam") == to_key("रामं")
    assert " " not in to_key("मा ते")


def test_key_empty_input():
    assert to_key("") == ""
    assert to_key("2.47 ।") == ""


def test_text_key_latin():
    assert text_key("  The Self, Is  NOT Born! ") == "the self is not born"
    assert text_key("Kṛṣṇa") == "krsna"


def test_text_key_keeps_devanagari():
    assert text_key("कर्म, योग।") == "कर्म योग"


def test_import_gives_non_empty_keys(client, db):
    source = Source(code="BG", title_en="Bhagavad Gita", aliases=["BG"], period="ancient")
    source.area = "gita_yoga"
    db.add(source)
    db.flush()
    db.add(Edition(source_id=source.id, code="BG-SAMPLE", title="Sample"))
    db.flush()
    headers = login_as(client, make_user(db, "developer", totp=True))
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    response = client.post("/api/v1/texts/import", json=data, headers=headers)
    assert response.status_code == 200, response.text
    rows = db.execute(select(Passage)).scalars().all()
    assert len(rows) == 3
    # The keys are written here, so the test does not repeat the code under test (m60).
    assert {row.ref: row.key_slp1 for row in rows} == {
        "BG 2.47": "karmaMyevADikArastemAPalezukadAcanamAkarmaPalaheturBUrmAtesaMgostvakarmaRi",
        "BG 2.20": (
            "najAyateMriyatevAkadAciMnAyaMBUtvABavitAvAnaBUyaajonityaSASvatoyaMpurARonahaMyatehaMyamAneSarIre"
        ),
        "BG 4.7": "yadAyadAhiDarmasyaglAnirBavatiBArataaByutTAnamaDarmasyatadAtmAnaMsfjAMyahaM",
    }


def test_nasal_ignores_word_spacing():
    assert to_key("तान् कर्म") == to_key("तान्कर्म")
    assert to_key("tān karma") == to_key("tānkarma")


def test_latin_case_is_ignored_unless_hk_capitals_inside_word():
    assert to_key("Karmanyevadhikaraste") == to_key("karmanyevadhikaraste")
    assert to_key("Rama") == to_key("rama")
    assert to_key("karmaNyevAdhikAraste") == to_key("कर्मण्येवाधिकारस्ते")


def test_joiners_do_not_split_words():
    assert to_key("सङ्‌गो") == to_key("सङ्गो")
    assert to_key("सङ्‍गो") == to_key("सङ्गो")


def test_dot_above_m_is_anusvara():
    assert to_key("rāmaṁ") == to_key("रामं")


def test_verse_word_splits_give_one_key():
    one = to_key("कर्मण्येवाधिकारस्ते मा फलेषु कदाचन")
    assert one == to_key("कर्मण्येवाधि कारस्ते माफलेषु कदाचन")
    assert one == to_key("karmaṇyevā dhikāraste mā phaleṣu kadācana")


def test_the_vedic_l_is_a_letter():
    key = to_key("अग्निमीळे")
    assert key == to_key("agnimīḻe") == to_key("agnimILe")
    assert len({key, to_key("अग्निमीले"), to_key("अग्निमीए")}) == 3
    assert to_key("मीळ्हुषे") == to_key("mīḻhuṣe") != to_key("मीउषे")


def test_the_case_of_iast_does_not_count():
    assert to_key("Ṁ") == to_key("Ṃ") == to_key("ṃ") != ""
    assert to_key("RĀMAṂ TAṆḌULAM") == to_key("rāmaṃ taṇḍulam")


def test_compared_part():
    assert compared_part("कर्म, योग। २.४७ 🙏") is None
    assert compared_part("karmaṇy eva 'dhikāras") is None
    assert compared_part(unicodedata.normalize("NFD", "karmaṇy é")) is None
    # One letter in Devanagari is sufficient: the search key has only this part.
    assert compared_part("Krishna says, मा फलेषु कदाचन! (good)") == "मा फलेषु कदाचन!"
    assert compared_part("abcकर्म सङ्‌गो") == "कर्म सङ्‌गो"
    assert compared_part("ma phalesu இல்லை нет") == "ma phalesu"
    # A danda is not a letter.
    assert compared_part("ma phalesu ।") is None


def test_text_key_removes_the_marks_of_latin_letters_and_keeps_the_vowel_signs_of_hindi():
    assert text_key("Café, NAÏVE") == text_key("cafe naive") == "cafe naive"
    assert text_key("कर्म का फल।") == "कर्म का फल"
