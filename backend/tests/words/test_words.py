"""The dictionary import and the word lookup."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import cli
from app.config import get_settings
from app.errors import AppError
from app.modules.audit.models import AuditEntry
from app.modules.register.models import Edition, Source
from app.modules.texts.models import Passage
from app.modules.words import service
from app.modules.words.analyzer import DictionaryAnalyzer, WordAnalyzer, get_analyzer
from app.modules.words.models import Dictionary, DictionaryEntry
from tests.conftest import login_as, make_user

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sample_dictionary.csv"
IMPORT = ["--code", "sample", "--title", "Sample", "--licence-note", "Written by the project"]


@pytest.fixture(autouse=True)
def command(db, monkeypatch):
    monkeypatch.setattr(cli, "get_engine", db.connection)
    monkeypatch.delenv("JG_WORD_ANALYZER", raising=False)
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def actor(db):
    return make_user(db, "developer")


def run_import(actor, *extra, path=FIXTURE):
    return cli.main(["import-dictionary", str(path), *(extra or IMPORT), "--actor", actor.email])


def csv_file(tmp_path, content, name="d.csv"):
    path = tmp_path / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def entry_count(db):
    return db.execute(select(func.count()).select_from(DictionaryEntry)).scalar_one()


def test_import_needs_licence_note(db, actor, capsys):
    argv = ["import-dictionary", str(FIXTURE), "--code", "s", "--title", "S", "--actor"]
    with pytest.raises(SystemExit):
        cli.main([*argv, actor.email])
    assert run_import(actor, "--code", "s", "--title", "S", "--licence-note", "  ") == 1
    assert "licence" in capsys.readouterr().err
    assert entry_count(db) == 0


def test_import_writes_entries_and_one_audit_record(db, actor):
    assert run_import(actor) == 0
    assert entry_count(db) == 5
    dictionary = db.execute(select(Dictionary)).scalar_one()
    assert dictionary.licence_note == "Written by the project"
    entry = db.execute(
        select(DictionaryEntry).where(DictionaryEntry.headword_dev == "धर्म")
    ).scalar_one()
    assert entry.senses == ["duty", "law", "right conduct"]
    actions = db.execute(select(AuditEntry.action).where(AuditEntry.action == "words.import"))
    assert len(actions.all()) == 1


def test_second_import_with_same_code_is_refused(db, actor, capsys):
    assert run_import(actor) == 0
    assert run_import(actor) == 1
    assert "sample" in capsys.readouterr().err
    assert entry_count(db) == 5


def test_import_bad_row_reports_line_and_adds_nothing(db, actor, tmp_path, capsys):
    path = csv_file(tmp_path, "headword,grammar,senses\nधर्म,noun,duty\n,noun,none\nयोग,noun,x\n")
    assert run_import(actor, path=path) == 1
    assert "Line 3" in capsys.readouterr().err
    assert entry_count(db) == 0
    assert db.execute(select(func.count()).select_from(Dictionary)).scalar_one() == 0


@pytest.mark.parametrize(
    "content",
    [
        "word,grammar,senses\nधर्म,noun,duty\n",
        "headword,grammar,senses\nधर्म,noun,\n",
        "headword,grammar,senses\n123,noun,duty\n",
        "headword,grammar,senses\nधर्म,noun\n",
        "headword,grammar,senses\nधर्म,noun,a\x00b\n",
        "headword,grammar,senses\n",
        b"\xff\xfe\x00",
    ],
)
def test_import_refuses_bad_files(db, actor, tmp_path, content):
    assert run_import(actor, path=csv_file(tmp_path, content)) == 1
    assert entry_count(db) == 0


def test_import_accepts_a_bom(db, actor, tmp_path):
    body = "headword,grammar,senses\nधर्म,,duty\n".encode("utf-8-sig")
    assert run_import(actor, path=csv_file(tmp_path, body)) == 0
    assert db.execute(select(DictionaryEntry.grammar)).scalar_one() == "Not stated"


def test_import_limits(db, actor, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_ROW_CHARS", 20)
    long_row = "headword,grammar,senses\nधर्म,noun," + "a" * 30 + "\n"
    assert run_import(actor, path=csv_file(tmp_path, long_row)) == 1
    monkeypatch.setattr(service, "MAX_FILE_BYTES", 10)
    assert run_import(actor, path=csv_file(tmp_path, "headword,grammar,senses\nx,y,z\n")) == 1
    assert entry_count(db) == 0


def test_actor_must_exist(db, capsys):
    argv = ["import-dictionary", str(FIXTURE), *IMPORT, "--actor", "nobody@example.org"]
    assert cli.main(argv) == 1
    assert "actor" in capsys.readouterr().err


def analyze(db, text):
    return DictionaryAnalyzer(db).analyze(text)


def test_lookup_devanagari_and_iast_give_same_entry(db, actor):
    run_import(actor)
    dev = analyze(db, "धर्म")[0]
    iast = analyze(db, "dharma")[0]
    assert dev.entries == iast.entries
    assert dev.entries[0]["senses"] == ["duty", "law", "right conduct"]
    assert dev.lemma == "धर्म"
    assert dev.grammar == "noun, masculine"
    assert iast.form == "dharma"


def test_two_entries_for_one_key_keep_their_order(db, actor):
    run_import(actor)
    form = analyze(db, "योग")[0]
    assert [entry["senses"] for entry in form.entries] == [["union", "discipline"], ["yoke"]]


def test_unknown_word_is_not_stated(db, actor):
    run_import(actor)
    form = analyze(db, "ज्ञान")[0]
    assert form.entries == []
    assert form.lemma == "Not stated"
    assert form.grammar == "Not stated"


def test_edges_are_removed_but_the_form_stays(db, actor):
    run_import(actor)
    forms = analyze(db, "कर्म॥ ॥ (धर्म,) 12")
    assert [form.form for form in forms] == ["कर्म॥", "(धर्म,)"]
    assert all(form.entries for form in forms)


def test_one_query_for_all_words(db, actor):
    run_import(actor)
    count = []
    from sqlalchemy import event

    def counter(*args):
        count.append(args[2])

    event.listen(db.connection(), "before_cursor_execute", counter)
    analyze(db, "धर्म कर्म योग अर्जुन ज्ञान")
    assert len(count) == 1


def test_analyzer_setting_selects_the_class(db, monkeypatch):
    assert isinstance(get_analyzer(db), DictionaryAnalyzer)
    monkeypatch.setenv("JG_WORD_ANALYZER", "tests.words.test_words:Other")
    get_settings.cache_clear()
    assert isinstance(get_analyzer(db), Other)
    monkeypatch.setenv("JG_WORD_ANALYZER", "no.such:Class")
    get_settings.cache_clear()
    with pytest.raises(AppError):
        get_analyzer(db)


class Other:
    def __init__(self, session):
        self.session = session

    def analyze(self, text):
        return []


def test_protocol_is_satisfied(db):
    analyzer: WordAnalyzer = DictionaryAnalyzer(db)
    assert analyzer.analyze("") == []


def add_passage(db, actor, padas):
    source = Source(code=uuid.uuid4().hex[:8], title_en="T", period="a", area="gita_yoga")
    db.add(source)
    db.flush()
    edition = Edition(source_id=source.id, code=uuid.uuid4().hex[:8], title="T")
    db.add(edition)
    db.flush()
    row = Passage(
        edition_id=edition.id,
        ref="1.1",
        padas=padas,
        text_dev=" ".join(padas),
        iast="x",
        key_slp1="x",
        created_by=actor.id,
    )
    db.add(row)
    db.flush()
    return row


def test_routes(db, client, actor):
    run_import(actor)
    reader = make_user(db, "reviewer", "gita_yoga", totp=True)
    passage = add_passage(db, actor, ["धर्म कर्म॥", "ज्ञान"])
    assert client.get("/api/v1/words?q=dharma").status_code == 401
    login_as(client, reader)
    body = client.get("/api/v1/words", params={"q": "dharma"}).json()
    assert body[0]["form"] == "dharma"
    assert body[0]["entries"][0]["dictionary"] == "sample"
    assert body[0]["entries"][0]["headword"] == "धर्म"
    body = client.get(f"/api/v1/passages/{passage.item_id}/words").json()
    assert [form["form"] for form in body] == ["धर्म", "कर्म॥", "ज्ञान"]
    assert body[2]["lemma"] == "Not stated"
    assert client.get(f"/api/v1/passages/{uuid.uuid4()}/words").status_code == 404
    assert client.get("/api/v1/words", params={"q": "a" * 201}).status_code == 422
    assert client.get("/api/v1/words", params={"q": "a\x00"}).status_code == 422
    assert client.get("/api/v1/words").status_code == 422


def test_routes_refuse_a_reader(db, client):
    reader = make_user(db, "reader")
    login_as(client, reader)
    assert client.get("/api/v1/words", params={"q": "a"}).status_code == 403


# Fix round 1


def audit_roles(db):
    rows = db.execute(select(AuditEntry.actor_role).where(AuditEntry.action == "words.import"))
    return rows.scalars().all()


def test_actor_without_a_role_is_refused(db, capsys):
    from app.modules.auth.models import User

    user = User(email="norole@example.org", display_name="N", password_hash="x", is_active=True)
    db.add(user)
    db.flush()
    assert run_import(user) == 1
    assert "role" in capsys.readouterr().err
    assert entry_count(db) == 0 and audit_roles(db) == []


@pytest.mark.parametrize("role", ["reviewer", "expert", "reader"])
def test_actor_with_another_role_is_refused(db, role, capsys):
    area = None if role == "reader" else "gita_yoga"
    assert run_import(make_user(db, role, area)) == 1
    assert "role" in capsys.readouterr().err
    assert entry_count(db) == 0


def test_inactive_actor_is_refused(db, actor, capsys):
    actor.is_active = False
    db.flush()
    assert run_import(actor) == 1
    assert "not active" in capsys.readouterr().err
    assert entry_count(db) == 0


def test_audit_record_has_the_real_role(db):
    assert run_import(make_user(db, "superadmin")) == 0
    assert audit_roles(db) == ["superadmin"]


def test_a_quoted_field_with_line_breaks_reports_its_first_line(db, actor, tmp_path, capsys):
    body = 'headword,grammar,senses\nधर्म,noun,"duty\nlaw\nright"\n,noun,"a\nb"\n'
    assert run_import(actor, path=csv_file(tmp_path, body)) == 1
    assert "Line 5" in capsys.readouterr().err
    body = 'headword,grammar,senses\nधर्म,"noun\nx\ny",\n'
    assert run_import(actor, path=csv_file(tmp_path, body)) == 1
    assert "Line 2" in capsys.readouterr().err


@pytest.mark.parametrize(
    "row, line",
    [('धर्म,noun,"a\n', 2), ('धर्म,"n"x,a\n', 2), ('योग,n,b\nधर्म,n,"a\nb\n', 3)],
)
def test_a_broken_quote_is_a_bad_row(db, actor, tmp_path, capsys, row, line):
    assert run_import(actor, path=csv_file(tmp_path, "headword,grammar,senses\n" + row)) == 1
    assert f"Line {line}" in capsys.readouterr().err
    assert entry_count(db) == 0


def test_code_is_stripped_and_compared_without_case(db, actor, capsys):
    assert run_import(actor, "--code", " Sample ", "--title", "S", "--licence-note", "n") == 0
    assert db.execute(select(Dictionary.code)).scalar_one() == "Sample"
    assert run_import(actor, "--code", "SAMPLE", "--title", "S", "--licence-note", "n") == 1
    assert "exists" in capsys.readouterr().err
    assert run_import(actor, "--code", "  ", "--title", "S", "--licence-note", "n") == 1
    assert entry_count(db) == 5


def test_a_parallel_import_with_the_same_code_gives_the_clear_error(db, actor, monkeypatch):
    assert run_import(actor) == 0
    monkeypatch.setattr(service, "_code_exists", lambda session, code: False)
    with pytest.raises(AppError) as error:
        service.import_dictionary(
            db,
            FIXTURE.read_bytes(),
            code="SAMPLE",
            title="S",
            licence_note="n",
            actor=actor,
            role="developer",
        )
    assert error.value.code == "dictionary_exists"
    assert entry_count(db) == 5


def test_the_size_is_examined_before_the_read(db, actor, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(service, "MAX_FILE_BYTES", 10)

    def fail(self):
        raise AssertionError("The file was read.")

    monkeypatch.setattr(Path, "read_bytes", fail)
    assert run_import(actor) == 1
    assert "too large" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["no.such:Class", "tests.words.test_words:Broken", "nomodule"])
def test_a_wrong_analyzer_gives_a_clear_error(db, monkeypatch, caplog, name):
    monkeypatch.setenv("JG_WORD_ANALYZER", name)
    get_settings.cache_clear()
    with pytest.raises(AppError) as error:
        get_analyzer(db)
    assert error.value.code == "analyzer_unavailable"
    assert "JG_WORD_ANALYZER" in error.value.message
    assert name in caplog.text


class Broken:
    def __init__(self):
        pass


def test_a_danda_between_two_words_divides_them_but_a_hyphen_does_not(db, actor):
    run_import(actor)
    forms = analyze(db, "धर्म।कर्म॥योग dharma-karma")
    assert [form.form for form in forms] == ["धर्म।", "कर्म॥", "योग", "dharma-karma"]
    assert [bool(form.entries) for form in forms] == [True, True, True, False]
    # A text in Latin letters has the danda as "|".
    assert [form.form for form in analyze(db, "dharma|karma||")] == ["dharma|", "karma||"]
