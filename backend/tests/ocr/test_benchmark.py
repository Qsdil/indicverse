import json

import cv2
import numpy as np
import pytest

from app import cli
from app.modules.ocr.benchmark import BenchmarkError, cer, run_benchmark, wer

FAKES = ["tests.ocr.fake_engines:a", "tests.ocr.fake_engines:b"]


def _page(folder, name, text):
    cv2.imwrite(str(folder / f"{name}.png"), np.full((60, 200), 255, dtype=np.uint8))
    (folder / f"{name}.txt").write_text(text, encoding="utf-8")


def test_cer_known_values():
    assert cer("abcd", "abcd") == 0
    assert cer("abcd", "abxd") == 0.25
    assert cer("", "abc") == 1.0
    assert cer("", "") == 0
    # One cluster is a letter with its signs. Spaces and line breaks become one space.
    assert cer("कर्म  x\ny", "कर्म x y") == 0
    assert cer("कर्म", "कम") == 0.5


def test_wer_known_values():
    assert wer("a b c d", "a b c d") == 0
    assert wer("a b c d", "a x c d") == 0.25


def test_missing_pair_stops(tmp_path):
    _page(tmp_path, "one", "text")
    cv2.imwrite(str(tmp_path / "two.png"), np.full((10, 10), 255, dtype=np.uint8))
    with pytest.raises(BenchmarkError, match="two.txt"):
        run_benchmark(tmp_path, FAKES)
    (tmp_path / "two.png").unlink()
    (tmp_path / "three.txt").write_text("x")
    with pytest.raises(BenchmarkError, match="three.png"):
        run_benchmark(tmp_path, FAKES)


def test_empty_folder_stops(tmp_path):
    with pytest.raises(BenchmarkError, match="no pages"):
        run_benchmark(tmp_path, FAKES)


def test_report_has_each_engine(tmp_path):
    _page(tmp_path, "p1", "कर्म a")
    _page(tmp_path, "p2", "कर्म x")
    report = run_benchmark(tmp_path, FAKES)
    assert set(report) == {"fake_a", "fake_b"}
    a = report["fake_a"]
    assert a["pages"] == 2
    assert 0 < a["cer"] < 1
    assert a["wer"] == 0.25
    assert a["seconds_per_page"] >= 0
    assert [page["page"] for page in a["worst_pages"]] == ["p2", "p1"]
    assert a["worst_pages"][1]["cer"] == 0


def test_only_five_worst_pages(tmp_path):
    for number in range(7):
        _page(tmp_path, f"p{number}", "कर्म a" + "x" * number)
    report = run_benchmark(tmp_path, FAKES)
    worst = report["fake_a"]["worst_pages"]
    assert len(worst) == 5
    assert worst[0]["page"] == "p6"


def test_engine_failure_stops_with_file_and_reason(tmp_path):
    _page(tmp_path, "bad", "x")
    with pytest.raises(BenchmarkError, match=r"bad\.png.*cannot read"):
        run_benchmark(tmp_path, ["tests.ocr.fake_engines:broken"])


def test_damaged_image_stops(tmp_path):
    (tmp_path / "bad.png").write_bytes(b"no image")
    (tmp_path / "bad.txt").write_text("x")
    with pytest.raises(BenchmarkError, match=r"bad\.png"):
        run_benchmark(tmp_path, FAKES)


def test_cli_prints_json(tmp_path, monkeypatch, capsys):
    _page(tmp_path, "p1", "कर्म a")
    settings = cli.get_settings()
    monkeypatch.setattr(settings, "ocr_engine_a", FAKES[0])
    monkeypatch.setattr(settings, "ocr_engine_b", FAKES[1])
    assert cli.main(["ocr-benchmark", str(tmp_path)]) == 0
    assert set(json.loads(capsys.readouterr().out)) == {"fake_a", "fake_b"}


def test_cli_failure_gives_exit_code_1(tmp_path, capsys):
    assert cli.main(["ocr-benchmark", str(tmp_path)]) == 1
    assert "no pages" in capsys.readouterr().err
