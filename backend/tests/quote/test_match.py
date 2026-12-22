import importlib.util
import json
import logging
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text

from app.modules.quote.params import QuoteParams, get_params
from app.modules.quote.service import check_quote
from app.modules.search.embed import EmbedError, FakeEmbedder
from app.modules.search.normalize import to_key
from app.modules.texts.models import Passage, Translation
from tests.conftest import publish_fixture

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"
SAMPLE = Path(__file__).resolve().parent.parent.parent / "seed" / "gita_sample.json"
PADAS_2_47 = [
    "कर्मण्येवाधिकारस्ते",
    "मा फलेषु कदाचन ।",
    "मा कर्मफलहेतुर्भूर्",
    "मा ते सङ्गोऽस्त्वकर्मणि ॥",
]
BG_2_47 = " ".join(PADAS_2_47)


@pytest.fixture
def published(db):
    publish_fixture(db, FIXTURE)


@pytest.fixture
def embedder():
    return FakeEmbedder()


def _check(db, embedder, value):
    return check_quote(db, value, embedder)


def test_exact_verse_found(db, published, embedder):
    result = _check(db, embedder, BG_2_47)
    assert result.verdict == "found"
    assert result.input_script == "devanagari"
    assert result.results[0].passage.ref == "BG 2.47"
    assert result.results[0].match_kind == "exact"
    assert len(result.results[0].comparison) == 4


def test_iast_verse_found(db, published, embedder):
    result = _check(db, embedder, "karmaṇy evādhikāras te mā phaleṣu kadācana")
    assert result.verdict == "found"
    assert result.input_script == "iast"
    assert result.results[0].passage.ref == "BG 2.47"


def test_verse_with_danda_and_numbers_is_found(db, published, embedder):
    value = BG_2_47.replace("॥", "॥२-४७॥")
    result = _check(db, embedder, value)
    assert result.verdict == "found"
    assert result.results[0].passage.ref == "BG 2.47"


def test_partial_verse_found(db, published, embedder):
    # Ruling R24: padas 3-4 only. The key is longer than 12 letters.
    result = _check(db, embedder, " ".join(PADAS_2_47[2:]))
    assert result.verdict == "found"
    assert result.results[0].passage.ref == "BG 2.47"


def test_one_pada_with_ocr_error_is_close_or_found(db, published, embedder):
    # Ruling R24: one pada with an error. Its trigram similarity to the verse is below 0.3.
    value = PADAS_2_47[2].replace("फ", "प")
    full_sim = db.execute(
        text("SELECT similarity(key_slp1, :k) FROM passages WHERE ref = 'BG 2.47'"),
        {"k": to_key(value)},
    ).scalar_one()
    assert full_sim < 0.3
    result = _check(db, embedder, value)
    assert result.verdict in ("found", "close_match")
    assert result.results[0].passage.ref == "BG 2.47"


def test_ocr_error_close_or_found(db, published, embedder):
    value = BG_2_47.replace("फलेषु", "पलेषु").replace("कदाचन", "कदाचव")
    result = _check(db, embedder, value)
    assert result.verdict in ("found", "close_match")
    assert result.results[0].passage.ref == "BG 2.47"


@pytest.mark.parametrize("value", ["कर्म", "karma"])
def test_short_input_is_never_found(db, published, embedder, value):
    assert _check(db, embedder, value).verdict != "found"


@pytest.mark.parametrize("value", ["मा", "mA", "karma", "कर्म"])
def test_too_short_input_is_not_found(db, published, embedder, value):
    # Ruling R26: a key shorter than min_close_key_len gives no close_match.
    result = _check(db, embedder, value)
    assert result.verdict == "not_found"
    assert result.results == []
    assert result.input_too_short is True


def test_reference_found(db, published, embedder):
    result = _check(db, embedder, "Gita 2.47")
    assert result.verdict == "found"
    assert result.input_too_short is False
    assert len(result.results) == 1
    assert result.results[0].match_kind == "reference"
    assert result.results[0].passage.ref == "BG 2.47"


def test_stored_translation_found(db, published, embedder):
    passage = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    stored = db.execute(
        select(Translation).where(Translation.passage_item_id == passage.item_id)
    ).scalar_one()
    # Ruling R39: a part of a translation ends at a word limit.
    result = _check(db, embedder, stored.text[:60].rsplit(" ", 1)[0])
    assert result.verdict == "found"
    assert result.results[0].match_kind == "translation"
    assert result.results[0].passage.ref == "BG 2.47"
    assert result.results[0].translation.id == stored.id


def test_unknown_translation_is_not_found_verdict(db, published, embedder):
    value = "You have a right to your actions but never to the fruits of your actions"
    assert _check(db, embedder, value).verdict != "found"


def test_misattributed_quote_not_found(db, published, embedder):
    result = _check(db, embedder, "Be the change that you wish to see in the world")
    assert result.verdict == "not_found"
    assert result.results == []
    assert [e.code for e in result.editions_searched] == ["BG-SAMPLE"]


def test_embedding_alone_never_found(db, published):
    class SameVector(FakeEmbedder):
        def embed(self, texts):
            return [FakeEmbedder._vector(BG_2_47) for _ in texts]

    result = _check(db, SameVector(), "zzzz qqqq")
    assert result.verdict == "close_match"
    assert result.results[0].match_kind == "semantic"
    assert result.results[0].passage.ref == "BG 2.47"


def test_embedder_error_keeps_char_steps(db, published, caplog):
    class Broken:
        def embed(self, texts):
            raise EmbedError("down")

    with caplog.at_level(logging.WARNING):
        found = _check(db, Broken(), BG_2_47)
        missing = _check(db, Broken(), "zzzz qqqq")
    assert found.verdict == "found"
    assert missing.verdict == "not_found"
    assert "down" in caplog.text


@pytest.mark.parametrize("value", ["१२३ ॥ 45 -- !", "   "])
def test_empty_key_is_not_found(db, published, embedder, value):
    result = _check(db, embedder, value)
    assert result.verdict == "not_found"
    assert result.results == []


def test_only_public_passages_match(db, embedder):
    # Nothing is released: the verse is not found.
    result = _check(db, embedder, BG_2_47)
    assert result.verdict == "not_found"
    assert result.editions_searched == []


def test_found_results_have_one_row_per_passage(db, published, embedder):
    result = _check(db, embedder, BG_2_47)
    refs = [r.passage.ref for r in result.results]
    assert len(refs) == len(set(refs))
    assert all(r.match_kind in ("exact", "chars", "translation") for r in result.results)


def test_get_params_reads_table_and_falls_back(db):
    assert get_params(db) == QuoteParams(
        found_ratio=100,
        close_ratio=75,
        semantic_min=0.72,
        min_found_key_len=12,
        translation_found_ratio=100,
        translation_min_len=30,
        min_close_key_len=8,
    )
    db.execute(text("UPDATE adapt_params SET value = 90 WHERE name = 'quote.found_ratio'"))
    db.execute(text("DELETE FROM adapt_params WHERE name = 'quote.close_ratio'"))
    params = get_params(db)
    assert params.found_ratio == 90
    assert params.close_ratio == 75
    stored = db.execute(
        text("SELECT value, reason FROM adapt_params WHERE name = 'quote.min_close_key_len'")
    ).one()
    assert tuple(stored) == (8, "initial value")
    db.execute(text("DELETE FROM adapt_params WHERE name = 'quote.min_close_key_len'"))
    assert get_params(db).min_close_key_len == 8
    db.execute(text("DELETE FROM adapt_params WHERE name = 'quote.semantic_min'"))
    assert get_params(db).semantic_min == 0.72


def test_one_pada_with_two_wrong_letters_is_close(db, embedder):
    # Ruling R30: the word similarity is 0.583, but the character score is 90.
    publish_fixture(db, SAMPLE)
    result = _check(db, embedder, "नैनं भिन्दन्ति शस्ताणि")
    assert result.verdict == "close_match"
    assert result.results[0].passage.ref == "BG 2.23"
    assert result.results[0].match_kind == "chars"


def test_a_short_text_with_two_wrong_letters_is_close(db, embedder):
    """m86: the word similarity of Postgres is 0, but the character score is 75."""
    publish_fixture(db, SAMPLE)
    result = _check(db, embedder, "न तोत्र्य")  # The verse has न योत्स्य.
    assert result.verdict == "close_match"
    assert (result.results[0].passage.ref, result.results[0].score) == ("BG 2.9", 75)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("फलेषु", "पलेषु"),  # one changed letter
        ("फलेषु", "फलेषुक"),  # one added letter
        ("फलेषु", "लेषु"),  # one deleted letter
        ("ऽस्त्वकर्मणि", "ऽस्तु कर्मणि"),  # the negation is lost
    ],
)
def test_one_different_letter_is_a_close_match(db, published, embedder, old, new):
    # Ruling R38: "found" needs all the normalized letters.
    value = BG_2_47.replace(old, new)
    assert value != BG_2_47
    result = _check(db, embedder, value)
    assert result.verdict == "close_match"
    assert result.results[0].passage.ref == "BG 2.47"


@pytest.mark.parametrize(
    "value",
    [
        "कर्मण्ये वाधिकारस् ते माफलेषु कदाचन मा कर्मफल हेतुर्भूर्मा तेसङ्गो ऽस्त्वकर्मणि",
        "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन | मा कर्मफलहेतुर्भूर्मा ते सङ्गोऽस्त्वकर्मणि ||2.47||",
        "karmaṇy evādhikāras te mā phaleṣu kadācana "
        "mā karmaphalahetur bhūr mā te saṅgo 'stv akarmaṇi",
    ],
)
def test_spaces_marks_numbers_and_script_do_not_count(db, published, embedder, value):
    result = _check(db, embedder, value)
    assert result.verdict == "found"
    assert result.results[0].passage.ref == "BG 2.47"
    assert all(t.same for row in result.results[0].comparison for t in row.stored + row.user)


def test_a_space_after_a_final_m_does_not_count(db, embedder):
    # BG 2.2 has "कश्मलमिदं". The user writes two words.
    publish_fixture(db, SAMPLE)
    result = _check(db, embedder, "कुतस्त्वा कश्मलम् इदं विषमे समुपस्थितम्")
    assert result.verdict == "found"
    assert result.results[0].passage.ref == "BG 2.2"


def test_translation_with_one_changed_word_is_a_close_match(db, published, embedder):
    passage = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    stored = db.execute(
        select(Translation.text).where(Translation.passage_item_id == passage.item_id)
    ).scalar_one()
    assert _check(db, embedder, stored).verdict == "found"
    words = stored.split()
    words[len(words) // 2] = "zebra"
    result = _check(db, embedder, " ".join(words))
    assert result.verdict == "close_match"
    assert result.results[0].passage.ref == "BG 2.47"


def test_each_sample_verse_needs_all_its_letters(db, embedder):
    publish_fixture(db, SAMPLE)
    passages = json.loads(SAMPLE.read_text(encoding="utf-8"))["passages"]
    assert len(passages) == 92
    for passage in passages:
        verse = " ".join(passage["padas"])
        exact = _check(db, embedder, verse)
        assert (exact.verdict, exact.results[0].passage.ref) == ("found", passage["ref"])
        # Delete the first consonant after the middle.
        half = len(verse) // 2
        at = next(i for i in range(half, len(verse)) if "क" <= verse[i] <= "ह")
        damaged = _check(db, embedder, verse[:at] + verse[at + 1 :])
        assert damaged.verdict == "close_match", passage["ref"]
        assert damaged.results[0].passage.ref == passage["ref"]


def test_migration_0013_sets_and_restores_the_found_limits(db):
    path = Path(__file__).resolve().parents[2] / "migrations/versions/0013_exact_found.py"
    migration = importlib.util.module_from_spec(
        spec := importlib.util.spec_from_file_location("migration_0013", path)
    )
    spec.loader.exec_module(migration)
    query = text(
        "SELECT value, version, reason FROM adapt_params "
        "WHERE name IN ('quote.found_ratio', 'quote.translation_found_ratio') ORDER BY name"
    )
    new = (100, 2, "user decision 2026-12-19: exact letters only")
    with Operations.context(MigrationContext.configure(db.connection())):
        assert [tuple(row) for row in db.execute(query)] == [new, new]
        migration.downgrade()
        assert [tuple(row) for row in db.execute(query)] == [
            (92, 1, "initial value"),
            (95, 1, "initial value"),
        ]
        migration.upgrade()
        assert [tuple(row) for row in db.execute(query)] == [new, new]


@pytest.mark.parametrize(
    ("ref", "value", "marked"),
    [
        # The negation is lost at the start of the quote.
        ("BG 2.25", "व्यक्तोऽयमचिन्त्योऽयमविकार्योऽयमुच्यते", ["व्यक्तोऽयमचिन्त्योऽयमविकार्योऽयमुच्यते"]),
        # The avagraha is missing.
        ("BG 2.47", "मा कर्मफलहेतुर्भूर्मा ते सङ्गोस्त्वकर्मणि", ["सङ्गोस्त्वकर्मणि"]),
        # The visarga is missing.
        ("BG 2.48", "योगस्थ कुरु कर्माणि सङ्गं त्यक्त्वा धनंजय", ["योगस्थ"]),
    ],
)
def test_a_different_word_is_a_close_match_with_a_mark(db, embedder, ref, value, marked):
    # Ruling R39.
    publish_fixture(db, SAMPLE)
    result = _check(db, embedder, value)
    assert result.verdict == "close_match"
    best = result.results[0]
    assert best.passage.ref == ref
    assert best.score < 100
    assert [t.text for row in best.comparison for t in row.user if not t.same] == marked
    assert any(not t.same for row in best.comparison for t in row.stored)


def test_a_part_of_an_english_word_is_not_found(db, published, embedder):
    passage = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    stored = db.execute(
        select(Translation.text).where(Translation.passage_item_id == passage.item_id)
    ).scalar_one()
    assert _check(db, embedder, " ".join(stored.split()[1:])).verdict == "found"
    assert _check(db, embedder, stored[1:]).verdict == "close_match"


def test_a_part_quote_that_ends_with_a_nasal_is_found(db, embedder):
    publish_fixture(db, SAMPLE)
    passages = json.loads(SAMPLE.read_text(encoding="utf-8"))["passages"]
    count = 0
    for passage in passages:
        words = " ".join(passage["padas"]).split()
        for end in range(1, len(words)):
            part = " ".join(words[:end])
            if words[end - 1].endswith(("न्", "ङ्", "ञ्", "ण्")) and len(to_key(part)) >= 12:
                result = _check(db, embedder, part)
                refs = [r.passage.ref for r in result.results]
                assert (result.verdict, passage["ref"] in refs) == ("found", True), part
                count += 1
    assert count >= 3


def test_a_semantic_result_does_not_replace_a_character_result(db, published):
    """m72: only the character result has a comparison."""

    class Near(FakeEmbedder):
        def embed(self, texts):
            return [self._vector(BG_2_47) for _ in texts]

    result = _check(db, Near(), BG_2_47.replace("फलेषु", "पलेषु"))
    assert result.verdict == "close_match"
    best = next(r for r in result.results if r.passage.ref == "BG 2.47")
    assert best.match_kind == "chars"
    assert [t.text for row in best.comparison for t in row.user if not t.same] == ["पलेषु"]


def test_a_vector_that_is_not_a_number_gives_no_result(db, published):
    class Zero:
        def embed(self, texts):
            return [[0.0] * 1024 for _ in texts]

    result = _check(db, Zero(), "zzzz qqqq wwww")
    assert (result.verdict, result.results) == ("not_found", [])


def test_the_compared_text_of_a_mixed_input(db, published, embedder):
    """m71: the search key of a mixed text has only its Devanagari words."""
    mixed = _check(db, embedder, f"abc{PADAS_2_47[0]} {PADAS_2_47[1]}")
    assert mixed.verdict == "close_match"
    assert mixed.results[0].passage.ref == "BG 2.47"
    assert mixed.compared_text == "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन"
    for value in (
        BG_2_47,
        BG_2_47.replace("फलेषु", "पलेषु"),
        f"{PADAS_2_47[0]} {PADAS_2_47[1]} (BG 2.47)",
        "BG 2.47",
        "abc कखग zzzz",  # nothing is located
    ):
        assert _check(db, embedder, value).compared_text is None, value


def test_semantic_results_do_not_push_out_a_character_result(db, embedder):
    """m166: three other verses with a near meaning must leave a place for the changed verse."""
    publish_fixture(db, SAMPLE)
    others = ["BG 2.1", "BG 2.2", "BG 2.3"]
    value = BG_2_47.replace("फलेषु", "पलेषु")
    vector = embedder.embed([value])[0]
    for passage in db.execute(select(Passage).where(Passage.ref.in_(others))).scalars():
        passage.embedding = vector
    db.flush()
    result = _check(db, embedder, value)
    assert [(r.passage.ref, r.match_kind) for r in result.results] == [
        ("BG 2.47", "chars"),
        ("BG 2.1", "semantic"),
        ("BG 2.2", "semantic"),
    ]


def test_the_result_tells_that_the_meaning_search_did_not_run(db, published, embedder):
    """m140: a reader must not get an incomplete search as a complete one."""

    class Broken:
        def embed(self, texts):
            raise EmbedError("timeout")

    two = f"{BG_2_47}\n\nzzzz qqqq wwww"
    for value in ("zzzz qqqq", BG_2_47.replace("फलेषु", "पलेषु"), two):
        assert _check(db, Broken(), value).semantic_skipped is True, value
        assert _check(db, embedder, value).semantic_skipped is False, value
    # These texts do not need the meaning search.
    for value in (BG_2_47, "abc"):
        assert _check(db, Broken(), value).semantic_skipped is False, value


def test_the_comparison_is_made_only_for_a_result(db, published, embedder, monkeypatch):
    """m73: a candidate that the score does not accept needs no comparison rows."""
    from app.modules.quote import service

    calls = []
    real = service.compare_rows
    monkeypatch.setattr(service, "compare_rows", lambda *args: calls.append(args) or real(*args))
    result = _check(db, embedder, "completely different words about weather today")
    assert (result.verdict, result.results) == ("not_found", [])
    assert calls == []
    result = _check(db, embedder, BG_2_47)
    assert [match.passage.ref for match in result.results] == ["BG 2.47"]
    assert len(calls) == 1


def test_a_passage_in_a_release_that_is_not_valid_is_not_found(db, published, embedder):
    """m74: the public check does not use a passage of a release with valid = false."""
    assert _check(db, embedder, BG_2_47).verdict == "found"
    db.execute(text("UPDATE releases SET valid = false"))
    db.expire_all()
    result = _check(db, embedder, BG_2_47)
    assert (result.verdict, result.results) == ("not_found", [])


def test_a_translation_that_is_not_released_is_not_a_result(db, published, embedder):
    """m74: the text of a translation that is a draft is not a public result."""
    query = select(Translation).where(Translation.language == "en")
    translation = db.execute(query).scalars().first()
    result = _check(db, embedder, translation.text)
    assert [match.translation.id for match in result.all_results][0] == translation.id
    assert result.verdict == "found"
    db.execute(
        text("UPDATE translations SET status = 'draft' WHERE id = :id"), {"id": translation.id}
    )
    db.expire_all()
    result = _check(db, embedder, translation.text)
    # Other translations are similar, so a close match is possible. The draft is not in it.
    assert result.verdict != "found"
    assert translation.id not in {m.translation.id for m in result.all_results if m.translation}
