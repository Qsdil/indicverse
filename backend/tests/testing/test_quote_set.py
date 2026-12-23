import json
import math
import os
from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import select

from app import cli
from app.config import get_settings
from app.modules.jobs.models import Job
from app.modules.search.embed import EmbedError, FakeEmbedder, OllamaEmbedder, embed_items
from app.modules.testing.quote_set import run_quote_set
from app.modules.testing.semantic import measure_semantic
from app.modules.texts.importer import ImportBody
from seed.fetch_sample import CHAPTERS
from tests.conftest import publish_fixture

SEED = Path(__file__).resolve().parent.parent.parent / "seed"
SAMPLE = SEED / "gita_sample.json"
QUOTE_SET = SEED / "quote_set_sample.json"
SEMANTIC_SET = SEED / "semantic_set_sample.json"
BG_2_47 = "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन"


def load(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def case(case_id, value, expected, ref) -> dict:
    return {
        "id": case_id,
        "input": value,
        "expected": expected,
        "expected_ref": ref,
        "kind": "exact",
    }


@pytest.fixture
def published(db):
    publish_fixture(db, SAMPLE)


def test_gita_sample_is_complete():
    data = load(SAMPLE)
    expected = [f"BG 2.{v}" for v in range(1, 73)] + [f"BG 12.{v}" for v in range(1, 21)]
    assert [p["ref"] for p in data["passages"]] == expected
    assert [t["ref"] for t in data["translations"]] == expected
    assert data["label"] == "sample"
    assert data["source_url"] and data["retrieved_at"] and data["licence_note"]


def test_full_gita_is_complete_and_can_be_imported():
    data = load(SEED / "gita_full.json")
    assert Counter(p["chapter"] for p in data["passages"]) == {
        chapter: count for chapter, (_, count) in CHAPTERS.items()
    }
    refs = [p["ref"] for p in data["passages"]]
    assert len(set(refs)) == 700
    assert [t["ref"] for t in data["translations"]] == refs
    assert len(ImportBody.model_validate(data).passages) == 700
    # The sample is a part of the full file, with the same text.
    sample = load(SAMPLE)
    for name in ("passages", "translations"):
        full = {item["ref"]: item for item in data[name]}
        assert [full[item["ref"]] for item in sample[name]] == sample[name]


def test_quote_set_has_the_necessary_cases():
    data = load(QUOTE_SET)
    cases = data["cases"]
    assert data["label"] == "sample"
    assert len(cases) >= 40
    assert len({c["id"] for c in cases}) == len(cases)
    kinds = Counter(c["kind"] for c in cases)
    minimum = {
        "exact": 10,
        "iast": 5,
        "ocr_error": 5,
        "translation": 5,
        "paraphrase": 5,
        "misattributed": 5,
        "reference": 3,
        "short": 2,
    }
    assert {kind: kinds[kind] for kind in minimum if kinds[kind] < minimum[kind]} == {}


def test_sample_quote_set_passes(db, published):
    cases = load(QUOTE_SET)["cases"]
    paraphrases = [c for c in cases if c["kind"] == "paraphrase"]
    report = run_quote_set(db, [c for c in cases if c not in paraphrases], FakeEmbedder())
    # A paraphrase needs real embeddings. Show its result, but do not count it.
    print("Paraphrases (not counted):", run_quote_set(db, paraphrases, FakeEmbedder()))
    print("Report:", report)
    assert report.total == len(cases) - len(paraphrases)
    assert report.false_found == 0, report.failures
    assert report.located_rate >= 0.90, report.failures
    # Ruling R38: "found" is exact, and each case has the verdict that the set expects.
    assert (report.located, report.real_quotes) == (30, 30)
    assert report.failures == []


def test_run_quote_set_counts_and_lists_failures(db, published):
    report = run_quote_set(
        db,
        [
            case("right", BG_2_47, "found", "BG 2.47"),
            case("wrong-ref", BG_2_47, "found", "BG 2.48"),
            case("must-not-be-found", BG_2_47, "not_found", None),
            case("not-located", "zzzz qqqq wwww xxxx vvvv", "close_match", "BG 2.1"),
            case("absent", "zzzz qqqq wwww xxxx vvvv", "not_found", None),
        ],
        FakeEmbedder(),
    )
    assert (report.total, report.real_quotes, report.located) == (5, 3, 1)
    assert report.false_found == 2
    assert report.located_rate == pytest.approx(1 / 3)
    assert [(f["id"], f["reasons"]) for f in report.failures] == [
        ("wrong-ref", ["false_found", "not_located"]),
        ("must-not-be-found", ["false_found", "verdict_differs"]),
        ("not-located", ["not_located", "verdict_differs"]),
    ]
    assert report.failures[0]["verdict"] == "found"
    assert report.failures[0]["refs"] == ["BG 2.47"]


def test_run_quote_set_reads_the_parts(db, published):
    two = BG_2_47 + "\nhello to all of you"
    report = run_quote_set(
        db,
        [case("mixed", two, "close_match", "BG 2.47"), case("other", two, "found", "BG 2.48")],
        FakeEmbedder(),
    )
    assert (report.false_found, report.located) == (0, 1)


def test_run_quote_set_with_no_real_quote(db):
    report = run_quote_set(db, [case("absent", "zzzz qqqq", "not_found", None)], FakeEmbedder())
    assert (report.real_quotes, report.located_rate) == (0, 0.0)


class _StoppedEmbedder:
    def embed(self, texts):
        raise EmbedError("The embedding service cannot be reached: stopped")


def test_run_quote_set_counts_the_cases_that_the_embedder_could_not_check(db, published):
    cases = [case("meaning", "the soul is never born", "not_found", None)]
    report = run_quote_set(db, cases, _StoppedEmbedder())
    assert report.semantic_skipped == 1
    assert [failure["reasons"] for failure in report.failures] == [["semantic_skipped"]]


def test_the_command_stops_with_an_error_if_the_embedder_stops_in_the_run(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "load_model", lambda: None)
    monkeypatch.setattr(cli, "get_worker_embedder", _StoppedEmbedder)
    path = tmp_path / "set.json"
    cases = [case("meaning", "the soul is never born", "not_found", None)]
    path.write_text(json.dumps({"label": "sample", "cases": cases}), encoding="utf-8")
    assert cli.main(["run-quote-set", str(path)]) == 1
    output = capsys.readouterr()
    assert json.loads(output.out)["semantic_skipped"] == 1
    assert (
        output.err
        == "The embedder stopped during the run for 1 cases. The result is not complete.\n"
    )


def test_cli_prints_the_report_as_json(tmp_path, monkeypatch, capsys):
    path = tmp_path / "set.json"
    path.write_text(
        json.dumps({"label": "sample", "cases": [case("a", "zzzz qqqq", "not_found", None)]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "load_model", lambda: None)
    monkeypatch.setattr(cli, "get_worker_embedder", FakeEmbedder)
    assert cli.main(["run-quote-set", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "total": 1,
        "false_found": 0,
        "located": 0,
        "real_quotes": 0,
        "located_rate": 0.0,
        "semantic_skipped": 0,
        "failures": [],
    }


@pytest.mark.skipif(os.environ.get("JG_OLLAMA_TESTS") != "1", reason="JG_OLLAMA_TESTS is not 1")
def test_sample_quote_set_with_ollama(db, published):
    settings = get_settings()
    embedder = OllamaEmbedder(settings.ollama_url, settings.embed_model)
    # publish_fixture wrote the vectors of FakeEmbedder. Write the real vectors.
    for job in db.execute(select(Job).where(Job.type == "embed_items")).scalars():
        embed_items(db, job.payload, embedder)
    report = run_quote_set(db, load(QUOTE_SET)["cases"], embedder)
    print("Report:", report)
    assert report.false_found == 0, report.failures
    assert report.located_rate >= 0.90, report.failures


def test_the_semantic_set_has_the_necessary_cases():
    """m123: the limit needs 20 or more cases of each kind."""
    cases = load(SEMANTIC_SET)["cases"]
    old = {c["input"] for c in load(QUOTE_SET)["cases"]}
    refs = {p["ref"] for p in load(SAMPLE)["passages"]}
    assert len({c["id"] for c in cases}) == len({c["input"] for c in cases}) == len(cases)
    assert not old & {c["input"] for c in cases}
    kinds = Counter(c["kind"] for c in cases)
    assert set(kinds) == {"paraphrase", "misattributed"} and min(kinds.values()) >= 20
    for one in cases:
        is_paraphrase = one["kind"] == "paraphrase"
        assert one["expected"] == ("close_match" if is_paraphrase else "not_found")
        assert (one["expected_ref"] in refs) if is_paraphrase else (one["expected_ref"] is None)


def test_the_character_steps_do_not_locate_a_misattributed_quote(db, published):
    cases = load(SEMANTIC_SET)["cases"]
    report = run_quote_set(db, cases, FakeEmbedder())
    assert report.false_found == 0
    wrong = [f["id"] for f in report.failures if f["expected_ref"] is None]
    assert wrong == []


class Near(FakeEmbedder):
    """Give a vector with a known similarity to the vector of a stored text."""

    def __init__(self, near: dict[str, tuple[str, float]]):
        self.near = near
        self.sizes: list[int] = []

    def embed(self, texts):
        self.sizes.append(len(texts))
        out = []
        for value in texts:
            text, nearness = self.near[value]
            one, other = self._vector(text), self._vector("a different direction")
            dot = sum(a * b for a, b in zip(one, other, strict=True))
            rest = [b - dot * a for a, b in zip(one, other, strict=True)]
            length = math.sqrt(sum(v * v for v in rest))
            height = math.sqrt(1 - nearness**2)
            out.append([nearness * a + height * b / length for a, b in zip(one, rest, strict=True)])
        return out


def test_measure_semantic(db, published):
    data = load(SAMPLE)
    verse = {p["ref"]: " ".join(p["padas"]) for p in data["passages"]}
    cases = [
        case("near", "a", "close_match", "BG 2.47"),
        case("far", "b", "close_match", "BG 2.48"),
        case("wrong-verse", "c", "close_match", "BG 2.49"),
        case("bad", "d", "not_found", None),
        case("worse", "e", "not_found", None),
    ]
    embedder = Near(
        {
            "a": (verse["BG 2.47"], 0.9),
            "b": (verse["BG 2.48"], 0.7),
            "c": (verse["BG 2.50"], 0.95),
            "d": (verse["BG 2.1"], 0.4),
            "e": (verse["BG 2.2"], 0.613),
        }
    )
    report = measure_semantic(db, cases, embedder)
    assert (report.paraphrases, report.misattributed, report.nearest_is_correct) == (3, 2, 2)
    assert report.highest_misattributed == pytest.approx(0.613, abs=1e-3)
    # This limit locates no misattributed quote.
    assert report.lowest_safe_limit == 0.62
    assert (report.limit_now, report.located_now, report.misattributed_now) == (0.72, 1, 0)
    assert report.located_at_safe_limit == 2
    assert [(c["id"], c["best_ref"]) for c in report.cases] == [
        ("near", "BG 2.47"),
        ("far", "BG 2.48"),
        ("wrong-verse", "BG 2.50"),
        ("bad", "BG 2.1"),
        ("worse", "BG 2.2"),
    ]
    assert report.cases[0]["similarity"] == pytest.approx(0.9, abs=1e-3)
    assert report.cases[2]["similarity"] is None


def test_measure_semantic_uses_batches(db, published):
    cases = [case(str(n), str(n), "not_found", None) for n in range(40)]
    embedder = Near({str(n): ("x", 0.5) for n in range(40)})
    measure_semantic(db, cases, embedder)
    assert embedder.sizes == [16, 16, 8]


def _set_file(tmp_path):
    path = tmp_path / "set.json"
    cases = [case("a", "zzzz qqqq", "not_found", None)]
    path.write_text(json.dumps({"label": "sample", "cases": cases}), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("command", ["run-quote-set", "measure-semantic"])
def test_the_measurements_stop_without_the_embedder(tmp_path, monkeypatch, capsys, command):
    """m89: without the embedder, the result would look like a low quality."""

    def down():
        raise EmbedError("The embedding service cannot be reached: down")

    monkeypatch.setattr(cli, "load_model", down)
    assert cli.main([command, _set_file(tmp_path)]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == (
        "The embedder is not available, so the command stops. "
        "The embedding service cannot be reached: down\n"
    )


def test_measure_semantic_needs_the_vectors_of_the_texts(engine, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_model", lambda: None)
    monkeypatch.setattr(cli, "get_worker_embedder", FakeEmbedder)
    assert cli.main(["measure-semantic", _set_file(tmp_path)]) == 1
    assert capsys.readouterr().err == "The public texts have no embeddings. Wait for the worker.\n"
