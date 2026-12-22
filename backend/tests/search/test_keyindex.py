"""The keys in memory that select the candidates of the search by letters (m85, R79)."""

import uuid

import pytest
from indic_transliteration import sanscript
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.orm import Session

from app.modules.quote import service
from app.modules.quote.parts import MIN_LINE_LETTERS, similarity
from app.modules.quote.service import check_quote, nearest_texts
from app.modules.releases.models import Release
from app.modules.releases.service import public_passages, public_translations
from app.modules.search import keyindex
from app.modules.search.embed import FakeEmbedder
from app.modules.search.keyindex import KeyIndex, KeyRow, public_keys, shortest_line
from app.modules.search.letters import parse_letters
from app.modules.search.normalize import to_key
from app.modules.testing.quote_set import run_quote_set
from app.modules.texts.importer import make_text
from app.modules.texts.models import Passage, Translation
from tests.conftest import publish_fixture
from tests.testing.test_quote_set import QUOTE_SET, SAMPLE, SEMANTIC_SET, load


def index_of(keys: list[str]) -> KeyIndex:
    return KeyIndex().changed([KeyRow(uuid.uuid4(), key, key, 0) for key in keys], set())


def keys_of(rows: list[KeyRow]) -> list[str]:
    return [row.key for row in rows]


def test_a_small_table_gives_all_its_keys():
    index = index_of(["abcdefgh", "zzzzzzzz"])
    assert keys_of(index.near("abcdefgh" * 3, 75)) == ["abcdefgh", "zzzzzzzz"]


def test_a_short_key_gives_all_the_keys_of_a_large_table(monkeypatch):
    """A short key with wrong letters possibly has no equal trigram (m86)."""
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", 0)
    index = index_of(["abcdefgh", "zzzzzzzz"])
    assert keys_of(index.near("abcdefgh", 75)) == ["abcdefgh", "zzzzzzzz"]


def test_a_long_key_gives_the_keys_with_sufficient_equal_letters_in_sequence(monkeypatch):
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", 0)
    letters = "abcdefghijklmnopqrstuvwxyz"
    # With 75, a text has 16 of the 26 letters of the key in sequence, or more.
    near = letters[:16] + "-" * 10
    index = index_of([near, letters[:15] + "-" * 11, letters[::-1]])
    assert keys_of(index.near(letters, 75)) == [near]


def test_a_text_that_the_score_accepts_is_always_near(monkeypatch):
    """Important 1 of Task 70: exchanged letters, or a lost and an added letter, break trigrams."""
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", 0)
    stored = "abcd" * 10
    # Each block "abcd" has two exchanged letters. No trigram of the key stays in the text.
    exchanged = "bacd" * 10
    pairs = [
        ("yeGwbRuUGCzkHiismUSBYIIDT", "yejGwbRUGLCkHiCiUmSBIHYDT"),
        (exchanged, stored),
    ]
    for key, other in pairs:
        assert service.scores(key, [other], 75), (key, other)
        assert keys_of(index_of([other]).near(key, 75)) == [other]


def test_a_key_that_is_much_longer_than_each_text_has_no_near_text(monkeypatch):
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", 0)
    index = index_of(["abcdefgh" * 3])
    # With 75, a text has 60% of the letters of the key or more.
    assert index.near("abcdefgh" * 5, 75) == index.rows
    assert index.near("abcdefgh" * 6, 75) == []


def test_each_key_with_a_wrong_letter_in_each_part_of_four_letters_is_near(monkeypatch):
    """This is the worst place of the wrong letters for the similarity 75."""
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", 0)
    for entry in load(SAMPLE)["passages"]:
        key = to_key(make_text(entry["padas"])[0])
        wrong = "".join("*" if place % 4 == 3 else letter for place, letter in enumerate(key))
        assert keys_of(index_of([key]).near(wrong, 75)) == [key]


def verses_of(rows: list[tuple[str, int]]) -> KeyIndex:
    return KeyIndex(is_verse=True).changed(
        [KeyRow(uuid.uuid4(), key, "", line) for key, line in rows], set()
    )


@pytest.mark.parametrize("script", ["devanagari", "iast", "hk", "capitals"])
def test_a_line_in_a_long_text_gives_its_verse(script):
    """The number of equal letters must not be more than the letters of the shortest line."""
    entries = [entry["padas"] for entry in load(SAMPLE)["passages"]]
    index = verses_of([(to_key(" ".join(padas)), shortest_line(padas)) for padas in entries])
    for place, padas in enumerate(entries):
        for line in [*padas, " ".join(padas)]:
            if len(parse_letters(line).base) < MIN_LINE_LETTERS:
                continue
            if script != "devanagari":
                line = make_text([line])[1]
            if script in ("hk", "capitals"):
                line = sanscript.transliterate(line, sanscript.IAST, sanscript.HK)
            if script == "capitals":
                # Here, to_key changes the long vowel at the start of a word, but a line has it.
                line = line[0].upper() + line[1:] if line[0] in "AIU" else line
            letters = parse_letters(f"kaka {line} kaka").base
            assert index.rows[place] in index.with_line(letters), line


def test_the_shortest_line_is_near_the_number_of_its_letters():
    """A small number selects too many verses, and each verse needs a slow parse."""
    for entry in load(SAMPLE)["passages"]:
        letters = min(len(to_key(pada)) for pada in entry["padas"])
        assert letters - 6 <= shortest_line(entry["padas"]) <= letters


def test_a_common_part_that_is_shorter_than_each_line_gives_no_verse():
    index = verses_of([("abcdefghijklmnop", 10), ("abcdefghijklmnop", 11)])
    assert index.with_line("-" * 20 + "abcdefghij" + "-" * 20) == index.rows[:1]
    assert index.with_line("abcde-" * 20) == []


def test_a_key_is_in_the_texts_that_contain_it():
    index = index_of(["abcdefgh", "xabcdex", "abcxbcde", "abc"])
    assert keys_of(index.containing("abcde")) == ["abcdefgh", "xabcdex"]
    assert keys_of(index.containing("bc")) == ["abcdefgh", "xabcdex", "abcxbcde", "abc"]
    assert index.containing("abcdefghi") == []


def test_a_key_in_a_different_script_has_no_near_text(monkeypatch):
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", 0)
    index = index_of(["the man of action"])
    assert index.near("कर्म फल त्याग", 75) == []
    assert index.near("the म", 75) == index.rows


@pytest.mark.parametrize("size", [10, 41, 60, 100])
@pytest.mark.parametrize("lowest", [40, 75, 90])
def test_the_fast_comparison_gives_the_same_scores(size, lowest):
    keys = [to_key(make_text(entry["padas"])[0]) for entry in load(SAMPLE)["passages"]]
    # "a" and "A" make some equal letters in all the keys.
    inputs = [key[:size].replace("a", "A") for key in keys] + [key[-size:] for key in keys]
    for one in inputs:
        expected = [
            (place, similarity(one, key))
            for place, key in enumerate(keys)
            if similarity(one, key) >= lowest
        ]
        assert sorted(service.scores(one, keys, lowest)) == expected


def test_a_change_keeps_the_places_of_the_other_keys():
    first = index_of(["abcdef", "bcdefg"])
    gone = first.rows[0].id
    second = first.changed([KeyRow(uuid.uuid4(), "cdefgh", "c", 0)], {gone})
    assert keys_of(second.near("abc", 75)) == ["bcdefg", "cdefgh"]
    # A different thread possibly uses the first index at this time.
    assert keys_of(first.near("abc", 75)) == ["abcdef", "bcdefg"]


@pytest.fixture
def large(monkeypatch):
    """Let the search use the steps for a large table, also for the sample."""
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", -1)


def test_the_steps_for_a_large_table_keep_the_verdicts(db, large):
    publish_fixture(db, SAMPLE)
    # FakeEmbedder does not know the meaning of a text, so it cannot find a paraphrase.
    cases = [c for c in load(QUOTE_SET)["cases"] if c["kind"] != "paraphrase"]
    report = run_quote_set(db, cases, FakeEmbedder())
    assert (report.false_found, report.located, report.real_quotes) == (0, 30, 30)
    wrong = run_quote_set(db, load(SEMANTIC_SET)["cases"], FakeEmbedder())
    assert wrong.false_found == 0
    assert [f["id"] for f in wrong.failures if f["expected_ref"] is None] == []


def test_the_meaning_index_gives_the_same_texts(db, monkeypatch):
    publish_fixture(db, SAMPLE)
    verse = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    vectors = [list(map(float, verse.embedding)), *FakeEmbedder().embed(["one", "two"])]

    def nearest():
        return [
            [(n.passage.ref, n.translation and n.translation.id, n.similarity) for n in found]
            for found in nearest_texts(db, vectors)
        ]

    exact = nearest()
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", 0)
    statements = []

    def note(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        assert nearest() == exact
    finally:
        event.remove(connection, "before_cursor_execute", note)
    assert exact[0][0][0] == "BG 2.47" and exact[0][0][2] == pytest.approx(1)
    assert [s for s in statements if "HALFVEC(1024)" in s]


def statements_of(db, work) -> list[str]:
    statements = []

    def note(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        work()
    finally:
        event.remove(connection, "before_cursor_execute", note)
    return statements


@pytest.mark.parametrize("rows", [-1, 5000])
def test_the_meaning_search_reads_only_the_texts_that_it_shows(db, monkeypatch, rows):
    """Almost no near text has the limit, but each row of a text needs some time."""
    monkeypatch.setattr(keyindex, "FULL_SEARCH_ROWS", rows)
    publish_fixture(db, SAMPLE)
    for column in (Passage.key_slp1, Translation.key_norm):
        public_keys(db, column)
    verse = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    vectors = [*FakeEmbedder().embed(["one", "two"]), list(map(float, verse.embedding))]
    found = []

    def work():
        found.extend(nearest_texts(db, vectors, 0.72))

    statements = statements_of(db, work)
    assert [[near.passage.ref for near in one] for one in found] == [[], [], ["BG 2.47"]]
    # One search in each of the two tables for all the vectors, and one query for the verse.
    assert len([s for s in statements if "<=>" in s]) == 2
    assert len([s for s in statements if "passages.padas" in s]) == 1
    assert not [s for s in statements if "translations.text" in s]


def test_a_text_without_a_number_does_not_read_the_sources(db, large):
    publish_fixture(db, SAMPLE)
    text = "\n".join(pada for entry in load(SAMPLE)["passages"][:5] for pada in entry["padas"])
    statements = statements_of(db, lambda: check_quote(db, text, FakeEmbedder()))
    assert not [s for s in statements if "sources.aliases" in s]


def test_the_setting_of_the_index_ends_with_the_transaction(engine, large):
    """A pooled connection must keep the database values after the commit."""
    with engine.connect() as connection:
        session = Session(bind=connection)
        nearest_texts(session, FakeEmbedder().embed(["one"]))
        query = text("SELECT current_setting('hnsw.ef_search')")
        assert connection.execute(query).scalar_one() == str(service.EF_SEARCH)
        session.commit()
        assert connection.execute(query).scalar_one() == "40"


def test_a_large_table_does_not_compute_the_slow_similarity(db, large):
    """word_similarity of Postgres needed 19 s for a text of 900 letters and 2,600 verses."""
    publish_fixture(db, SAMPLE)
    statements = []

    def note(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        assert check_quote(db, " ".join(["xyzzy"] * 160), FakeEmbedder()).verdict == "not_found"
    finally:
        event.remove(connection, "before_cursor_execute", note)
    assert not [s for s in statements if "similarity(" in s]


def test_a_short_text_with_no_equal_trigram_is_close(db, large):
    """Important 1: "natotrya" and "nayotsya" have no equal trigram, but the score is 75."""
    publish_fixture(db, SAMPLE)
    result = check_quote(db, "न तोत्र्य", FakeEmbedder())
    assert (result.verdict, result.results[0].passage.ref) == ("close_match", "BG 2.9")


def test_a_verse_in_a_long_text_on_one_line_is_found(db, large):
    """Important 2: the other words must not hide the verse from the search."""
    publish_fixture(db, SAMPLE)
    data = load(SAMPLE)
    # One word of each verse. These words have more rare trigrams than the verse at the end.
    words = " ".join(entry["padas"][-1].split()[0] for entry in data["passages"])
    lost = []
    for verse in data["passages"][::4]:
        line = " ".join(verse["padas"]).replace("।", "").replace("॥", "")
        result = check_quote(db, f"{words} {line}", FakeEmbedder())
        found = [r.passage.ref for p in result.parts if p.verdict == "found" for r in p.results]
        if verse["ref"] not in found:
            lost.append((verse["ref"], result.verdict))
    assert lost == []


def test_the_verses_of_a_long_text_are_not_limited_to_the_number_of_exact_texts(
    db, large, monkeypatch
):
    """A long text on one line has many verses that can have a line in it by chance."""
    publish_fixture(db, SAMPLE)
    monkeypatch.setattr(service, "CONTAINING_LIMIT", 3)
    # The public text has at most 1,000 characters.
    data = load(SAMPLE)["passages"][:10]
    lines = [" ".join(v["padas"]).replace("।", "").replace("॥", "") for v in data]
    result = check_quote(db, " ".join(lines), FakeEmbedder())
    found = {r.passage.ref for p in result.parts if p.verdict == "found" for r in p.results}
    assert {v["ref"] for v in data} - found == set()


def test_a_large_table_also_finds_a_short_text_with_two_wrong_letters(db, large):
    """m86: the limit of Postgres for the similarity removed such a text."""
    publish_fixture(db, SAMPLE)
    result = check_quote(
        db, "योगस्थः कुरु कर्माणि".replace("ग", "क").replace("र्मा", "र्पा"), FakeEmbedder()
    )
    assert (result.verdict, result.results[0].passage.ref) == ("close_match", "BG 2.48")


def test_a_private_text_does_not_take_the_place_of_a_public_text(db, large, monkeypatch):
    publish_fixture(db, SAMPLE)
    monkeypatch.setattr(service, "FUZZY_LIMIT", 1)
    verse = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    value = verse.text_dev.replace("फलेषु", "पलेषु")
    for status, release in (("draft", verse.release_id), ("released", None)):
        db.add(
            Passage(
                item_id=uuid.uuid4(),
                edition_id=verse.edition_id,
                ref=f"BG 0.{status}",
                padas=[value],
                text_dev=value,
                iast="a",
                key_slp1=to_key(value),
                status=status,
                version=1,
                release_id=release,
            )
        )
    db.flush()
    result = check_quote(db, value, FakeEmbedder())
    assert [(r.passage.ref, r.match_kind) for r in result.results] == [("BG 2.47", "chars")]


def ids_of(db, column) -> set[uuid.UUID]:
    index = public_keys(db, column)
    return {row.id for row in index.near("", 0)}


def test_the_index_follows_the_releases(db):
    publish_fixture(db, SAMPLE)
    for column, public in (
        (Passage.key_slp1, public_passages(db)),
        (Translation.key_norm, public_translations(db)),
    ):
        ids = set(db.execute(public.with_only_columns(column.class_.id)).scalars())
        assert ids and ids_of(db, column) == ids
    release = db.execute(select(Release).where(Release.valid.is_(True))).scalars().first()
    release.valid = False
    db.flush()
    assert ids_of(db, Passage.key_slp1) == ids_of(db, Translation.key_norm) == set()
    release.valid = True
    db.flush()
    assert len(ids_of(db, Passage.key_slp1)) > 0


def test_one_check_reads_the_releases_one_time(db, large):
    """A long text has many parts, and each part needs the two indexes."""
    publish_fixture(db, SAMPLE)
    lines = [pada for entry in load(SAMPLE)["passages"][:5] for pada in entry["padas"]]
    text = "\n".join(line.replace("त", "क") for line in lines)
    check_quote(db, "धर्मक्षेत्रे", FakeEmbedder())
    statements = []

    def note(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        result = check_quote(db, text, FakeEmbedder())
    finally:
        event.remove(connection, "before_cursor_execute", note)
    assert len(result.parts) > 2
    assert len([s for s in statements if "md5(" in s]) == 2
    # The index shows that no text contains a part, so no query is necessary.
    assert not [s for s in statements if "LIKE" in s and "adapt_params" not in s]


def test_an_old_index_does_not_show_a_text_that_is_not_public(db, monkeypatch):
    """A different process can withdraw a text while this process has an old index."""
    publish_fixture(db, SAMPLE)
    value = "कर्मण्येवाधिकारस्ते मा पलेषु कदाचन"
    english = db.execute(select(Translation).where(Translation.text.contains("action"))).scalars()
    words = english.first().text.replace("action", "auction")
    old = {str(c): public_keys(db, c) for c in (Passage.key_slp1, Translation.key_norm)}
    monkeypatch.setattr(service, "public_keys", lambda session, column: old[str(column)])
    assert check_quote(db, value, FakeEmbedder()).all_results
    assert check_quote(db, words, FakeEmbedder()).all_results
    release = db.execute(select(Release).where(Release.valid.is_(True))).scalar_one()
    changes = [(Passage, "status", "replaced"), (Passage, "release_id", None)]
    for model, name, new in changes:
        with db.begin_nested() as point:
            db.execute(update(model).values({name: new}))
            for quote in (value, words):
                assert check_quote(db, quote, FakeEmbedder()).all_results == []
            point.rollback()
    release.valid = False
    db.flush()
    for quote in (value, words):
        assert check_quote(db, quote, FakeEmbedder()).all_results == []
    release.valid = True
    db.flush()
    db.execute(delete(Translation))
    db.execute(delete(Passage))
    for quote in (value, words):
        assert check_quote(db, quote, FakeEmbedder()).all_results == []


def test_the_index_of_each_process_gets_a_new_release(db, monkeypatch):
    """The index has no message from the process that makes the release."""
    processes: list[dict] = [{}, {}]
    for indexes in processes:
        monkeypatch.setattr(keyindex, "_indexes", indexes)
        assert ids_of(db, Passage.key_slp1) == set()
    publish_fixture(db, SAMPLE)
    for indexes in processes:
        monkeypatch.setattr(keyindex, "_indexes", indexes)
        result = check_quote(db, "कर्मण्येवाधिकारस्ते मा पलेषु कदाचन", FakeEmbedder())
        assert (result.verdict, result.results[0].passage.ref) == ("close_match", "BG 2.47")


def test_the_index_reads_each_key_only_one_time(db):
    """The keys of 50,000 verses need some seconds."""
    publish_fixture(db, SAMPLE)
    public_keys(db, Passage.key_slp1)
    statements = []

    def note(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        public_keys(db, Passage.key_slp1)
    finally:
        event.remove(connection, "before_cursor_execute", note)
    assert len(statements) == 1 and "passages" not in statements[0]


def test_an_exact_verse_does_not_need_the_fuzzy_search(db, monkeypatch):
    """The fuzzy search is the slowest step. It cannot add a better result to an exact one."""
    publish_fixture(db, SAMPLE)
    verse = load(SAMPLE)["passages"][46]
    used = []
    monkeypatch.setattr(service, "scores", lambda *values: used.append(values) or [])
    result = check_quote(db, " ".join(verse["padas"]), FakeEmbedder())
    assert (result.verdict, result.results[0].passage.ref) == ("found", "BG 2.47")
    assert used == []
    check_quote(db, " ".join(verse["padas"]).replace("फ", "प"), FakeEmbedder())
    assert used
