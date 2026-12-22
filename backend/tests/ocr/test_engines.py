import json
import stat
import unicodedata

import cv2
import numpy as np
import pytest
from rapidfuzz.distance import Levenshtein

from app.modules.ocr import engines
from app.modules.ocr.cleanup import clean
from app.modules.ocr.engines import (
    EngineError,
    OcrEngine,
    OcrLine,
    TesseractEngine,
    load_engine,
    parse_tsv,
)
from tests.conftest import BACKEND_DIR
from tests.ocr import fake_engines

HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)
# The output of Tesseract for a page with two blocks. The second block has an empty word.
SAMPLE = f"""{HEADER}
1\t1\t0\t0\t0\t0\t0\t0\t1100\t800\t-1\t
2\t1\t1\t0\t0\t0\t150\t164\t430\t190\t-1\t
3\t1\t1\t1\t0\t0\t150\t164\t430\t190\t-1\t
4\t1\t1\t1\t1\t0\t150\t164\t424\t60\t-1\t
5\t1\t1\t1\t1\t1\t150\t164\t424\t60\t91.5\tकर्मण्येवाधिकारस्ते
4\t1\t1\t1\t2\t0\t150\t280\t430\t74\t-1\t
5\t1\t1\t1\t2\t1\t150\t294\t57\t44\t96\tमा
5\t1\t1\t1\t2\t2\t222\t280\t130\t74\t90\t"फलेषु
5\t1\t1\t1\t2\t3\t368\t294\t176\t44\t84\tकदाचन
2\t1\t2\t0\t0\t0\t10\t700\t50\t20\t-1\t
3\t1\t2\t1\t0\t0\t10\t700\t50\t20\t-1\t
4\t1\t2\t1\t1\t0\t10\t700\t50\t20\t-1\t
5\t1\t2\t1\t1\t1\t10\t700\t50\t20\t95\t \n"""


@pytest.fixture(autouse=True)
def clean_rate_counters():
    """Replace the fixture of tests/conftest.py. These tests run in Docker without a database."""


# The real program gives this output for a page without text.
BLANK = f"printf '%s\\n' '{HEADER}'"

INSTALLED = """if [ "$1" = --list-langs ]; then
  echo 'List of available languages in "/data/" (2):'; echo hin; echo san
else
  echo 'tesseract 5.5.0'; echo ' leptonica-1.84.1'
fi"""


@pytest.fixture
def program(tmp_path, monkeypatch):
    """Put a shell script with the name tesseract in the path."""

    def make(script):
        folder = tmp_path / "bin"
        folder.mkdir()
        file = folder / "tesseract"
        file.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        file.chmod(file.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")

    return make


def _engine(**changes):
    values = {"name": "t", "languages": "san+hin", "psm": 3, "cleanup_profile": "a"}
    return TesseractEngine(**(values | changes))


def test_tsv_to_lines():
    result = parse_tsv(SAMPLE)
    assert result.lines == [
        OcrLine("कर्मण्येवाधिकारस्ते", 0.915, (150, 164, 424, 60)),
        OcrLine('मा "फलेषु कदाचन', 0.9, (150, 280, 430, 74)),
    ]
    assert result.text == 'कर्मण्येवाधिकारस्ते\nमा "फलेषु कदाचन'
    # The mean of the four words.
    assert result.confidence == pytest.approx((91.5 + 96 + 90 + 84) / 400, abs=1e-4)


def test_tsv_of_a_blank_page():
    result = parse_tsv(f"{HEADER}\n1\t1\t0\t0\t0\t0\t0\t0\t60\t40\t-1\t\n")
    assert (result.text, result.confidence, result.lines) == ("", 0.0, [])


def test_the_command_of_the_engine(program, tmp_path, monkeypatch):
    monkeypatch.setenv("JG_SECRET_KEY", "secret")
    program(f'printf "%s\\n" "$@" > {tmp_path}/arguments; env > {tmp_path}/environment; {BLANK}')
    _engine().read(tmp_path / "a.png")
    arguments = (tmp_path / "arguments").read_text().splitlines()
    assert arguments == [str(tmp_path / "a.png"), "stdout", "-l", "san+hin", "--psm", "3", "tsv"]
    environment = (tmp_path / "environment").read_text()
    assert "OMP_THREAD_LIMIT=1" in environment
    assert "secret" not in environment


def test_file_name_is_not_a_shell_command(program, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    program(f'printf "%s" "$1" > {tmp_path}/argument; {BLANK}')
    path = tmp_path / "page.png; touch x"
    _engine().read(path)
    assert (tmp_path / "argument").read_text() == str(path)
    assert not (tmp_path / "x").exists()


def test_the_time_limit_stops_the_program(program, tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "MAX_SECONDS", 0.2)
    program("exec sleep 30")
    with pytest.raises(EngineError, match="more than 0.2 seconds"):
        _engine().read(tmp_path / "a.png")


def test_an_error_of_the_program_gives_its_message(program, tmp_path):
    program("echo 'Could not initialize tesseract.' >&2; exit 1")
    with pytest.raises(RuntimeError, match="Could not initialize tesseract"):
        _engine().read(tmp_path / "a.png")


def test_a_missing_language_is_not_a_result(program, tmp_path):
    """Tesseract reads the page with the other languages and gives the exit code 0."""
    message = "Error opening data file san.traineddata\nFailed loading language '\\''san'\\''"
    program(f"printf '%b\\n' '{message}' >&2; {BLANK}")
    with pytest.raises(RuntimeError, match="Tesseract has no data for a language.*'san'"):
        _engine().read(tmp_path / "a.png")


@pytest.mark.parametrize("output", ["", "कर्म", HEADER.replace("conf", "x")])
def test_output_that_is_not_tsv_is_not_a_blank_page(program, tmp_path, output):
    program(f"printf '%s\\n' '{output}'")
    with pytest.raises(RuntimeError, match="not a TSV table"):
        _engine().read(tmp_path / "a.png")


def test_a_blank_page_is_an_empty_result(program, tmp_path):
    program(f"echo 'Empty page!!' >&2; {BLANK}")
    assert _engine().read(tmp_path / "a.png") == engines.OcrResult("", 0.0, [])


@pytest.mark.parametrize("name", ["KILL", "TERM"])
def test_a_stopped_program_gives_the_signal(program, tmp_path, name):
    program(f"kill -{name} $$")
    with pytest.raises(RuntimeError, match=rf"The system stopped .*\(SIG{name}\)"):
        _engine().read(tmp_path / "a.png")


@pytest.mark.parametrize("name", ["SEGV", "ABRT"])
def test_a_crash_of_the_program_comes_from_the_page(program, tmp_path, name):
    program(f"ulimit -c 0; kill -{name} $$")
    with pytest.raises(EngineError, match=rf"cannot read the page.*\(SIG{name}\)"):
        _engine().read(tmp_path / "a.png")


def test_a_missing_program_gives_a_clear_message(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RuntimeError, match="program tesseract is not installed"):
        _ = _engine().version


def test_the_version_comes_from_the_program(program):
    program(INSTALLED)
    assert _engine().version == "tesseract 5.5.0"


def test_the_version_needs_all_the_languages(program):
    program(INSTALLED)
    with pytest.raises(RuntimeError, match=r"no data for a language: script/Devanagari, eng$"):
        _ = _engine(languages="script/Devanagari+san+eng").version


def test_the_two_engines_of_the_plan():
    a = load_engine("app.modules.ocr.engines:tesseract_a")
    b = load_engine("app.modules.ocr.engines:tesseract_b")
    assert isinstance(a, TesseractEngine) and isinstance(b, TesseractEngine)
    assert (a.name, a.languages, a.cleanup_profile) == (
        "tesseract_a",
        "script/Devanagari+san+hin+eng",
        "a",
    )
    assert (b.name, b.languages, b.cleanup_profile) == ("tesseract_b", "san+hin+eng", "b")


def test_load_engine_gives_the_object():
    engine: OcrEngine = load_engine("tests.ocr.fake_engines:a")
    assert engine is fake_engines.a


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("tesseract_a", "module:name"),
        ("app.modules.ocr.nothing:a", "No module named 'app.modules.ocr.nothing'"),
        ("app.modules.ocr.engines:nothing", "has no attribute 'nothing'"),
        ("tests.ocr.fake_engines:not_an_engine", "not an OCR engine"),
        ("tests.ocr.fake_engines:wrong_profile", "cleanup_profile"),
    ],
    ids=["no-colon", "module", "name", "type", "profile"],
)
def test_bad_engine_path_message(path, reason):
    with pytest.raises(ValueError, match=reason) as caught:
        load_engine(path)
    assert repr(path) in str(caught.value)


def _letters(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


@pytest.mark.tesseract
@pytest.mark.parametrize("engine", [engines.tesseract_a, engines.tesseract_b], ids=["a", "b"])
def test_reads_printed_devanagari(engine, tmp_path):
    """The page has BG 2.47 in the font Tiro Devanagari Sanskrit."""
    fixtures = BACKEND_DIR / "tests/fixtures"
    sample = json.loads((fixtures / "bg_sample.json").read_text(encoding="utf-8"))
    verse = next(item for item in sample["passages"] if item["ref"] == "BG 2.47")
    expected = _letters(" ".join(verse["padas"]))
    image = cv2.imread(str(fixtures / "bg_2_47_page.png"), cv2.IMREAD_GRAYSCALE)
    path = tmp_path / "page.png; touch x"
    cleaned = clean(image, engine.cleanup_profile).image
    path.write_bytes(cv2.imencode(".png", cleaned)[1].tobytes())
    result = engine.read(path)
    errors = Levenshtein.distance(expected, _letters(result.text))
    assert errors / len(expected) < 0.15, result.text
    assert len(result.lines) == 4
    assert engine.version.startswith("tesseract 5")


@pytest.mark.tesseract
@pytest.mark.parametrize("engine", [engines.tesseract_a, engines.tesseract_b], ids=["a", "b"])
def test_reads_a_blank_page(engine, tmp_path):
    path = tmp_path / "blank.png"
    cv2.imwrite(str(path), np.full((800, 600), 255, np.uint8))
    assert engine.read(path).lines == []


@pytest.mark.tesseract
def test_the_real_program_with_a_missing_language(tmp_path):
    path = BACKEND_DIR / "tests/fixtures/bg_2_47_page.png"
    engine = _engine(languages="script/Missing+san")
    with pytest.raises(RuntimeError, match="no data for a language.*script/Missing"):
        engine.read(path)
    with pytest.raises(RuntimeError, match="no data for a language: script/Missing$"):
        _ = engine.version


@pytest.mark.tesseract
def test_the_real_program_without_the_tsv_format(monkeypatch):
    path = BACKEND_DIR / "tests/fixtures/bg_2_47_page.png"
    run = TesseractEngine._run
    monkeypatch.setattr(TesseractEngine, "_run", lambda self, *a: run(self, *a[:-1]))
    with pytest.raises(RuntimeError, match="not a TSV table"):
        _engine().read(path)
