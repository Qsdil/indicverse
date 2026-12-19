import json
import os
from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import select

from app import cli
from app.config import get_settings
from app.modules.jobs.models import Job
from app.modules.search.embed import FakeEmbedder, OllamaEmbedder, embed_items
from app.modules.testing.quote_set import run_quote_set
from tests.conftest import publish_fixture

SEED = Path(__file__).resolve().parent.parent.parent / "seed"
SAMPLE = SEED / "gita_sample.json"
QUOTE_SET = SEED / "quote_set_sample.json"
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


def test_cli_prints_the_report_as_json(tmp_path, monkeypatch, capsys):
    path = tmp_path / "set.json"
    path.write_text(
        json.dumps({"label": "sample", "cases": [case("a", "zzzz qqqq", "not_found", None)]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "get_embedder", FakeEmbedder)
    assert cli.main(["run-quote-set", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "total": 1,
        "false_found": 0,
        "located": 0,
        "real_quotes": 0,
        "located_rate": 0.0,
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
