"""Measure the OCR engines on pages with a known correct text."""

import re
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any

from rapidfuzz.distance import Levenshtein

from app.modules.jobs.service import JobFailed
from app.modules.ocr.cleanup import Profile, clean
from app.modules.ocr.diff import clusters
from app.modules.ocr.engines import load_engine
from app.modules.ocr.service import _read_page, _write_png

WORST_PAGES = 5


class BenchmarkError(Exception):
    """The command cannot give correct numbers. The message names the file."""


def _spaces(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _errors(expected: list[str], actual: list[str]) -> tuple[int, int]:
    """Give the number of edits and the length of the expected text."""
    if not expected:
        return len(actual), 0
    return Levenshtein.distance(expected, actual), len(expected)


def _rate(edits: int, length: int) -> float:
    if length:
        return edits / length
    return 1.0 if edits else 0.0


def _cer_parts(expected: str, actual: str) -> tuple[int, int]:
    return _errors(clusters(_spaces(expected)), clusters(_spaces(actual)))


def _wer_parts(expected: str, actual: str) -> tuple[int, int]:
    return _errors(_spaces(expected).split(), _spaces(actual).split())


def cer(expected: str, actual: str) -> float:
    """Edit distance of the NFC grapheme clusters, divided by the expected length."""
    return _rate(*_cer_parts(expected, actual))


def wer(expected: str, actual: str) -> float:
    """Edit distance of the words, divided by the number of expected words."""
    return _rate(*_wer_parts(expected, actual))


def _find_pairs(directory: Path) -> list[tuple[Path, Path]]:
    if not directory.is_dir():
        raise BenchmarkError(f"{directory} is not a folder.")
    images: dict[str, Path] = {}
    # The extension of an image can have capital letters, for example page.PNG.
    for path in sorted(directory.iterdir()):
        if path.suffix.lower() != ".png":
            continue
        if path.stem in images:
            other = images[path.stem].name
            raise BenchmarkError(f"The files {other} and {path.name} are for the same page.")
        images[path.stem] = path
    texts = {path.stem: path for path in directory.glob("*.txt")}
    for name in sorted(images.keys() | texts.keys()):
        if name not in texts:
            raise BenchmarkError(f"The file {name}.txt is missing for {name}.png.")
        if name not in images:
            raise BenchmarkError(f"The file {name}.png is missing for {name}.txt.")
    if not images:
        raise BenchmarkError(f"The folder {directory} has no pages (name.png and name.txt).")
    return [(images[name], texts[name]) for name in sorted(images)]


def run_benchmark(directory: Path, engine_paths: list[str]) -> dict[str, Any]:
    """Read each page with each engine. Use the cleanup and the engine settings of the job.

    The time of a page is the time of engine.read. The cleanup is not in it.
    A failure of one page stops the function, so a bad page never leaves the numbers.
    """
    pairs = _find_pairs(directory)
    try:
        engines = [load_engine(path) for path in engine_paths]
    except ValueError as error:
        raise BenchmarkError(str(error)) from error
    totals: dict[str, dict[str, Any]] = {}
    for engine in engines:
        if engine.name in totals:
            raise BenchmarkError(f"Two engines have the name {engine.name}. Give each one a name.")
        try:
            engine.version
        except Exception as error:
            raise BenchmarkError(f"Engine {engine.name}: {error}") from error
        totals[engine.name] = {"cer": [0, 0], "wer": [0, 0], "seconds": 0.0, "pages": []}
    for image_path, text_path in pairs:
        try:
            # "utf-8-sig" removes the byte order mark that some editors write.
            expected = text_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as error:
            raise BenchmarkError(f"{text_path.name}: the text is not UTF-8.") from error
        try:
            image = _read_page(image_path)
        except JobFailed as error:
            raise BenchmarkError(f"{image_path.name}: {error}") from error
        with tempfile.TemporaryDirectory() as folder:
            cleaned: dict[Profile, Path] = {}
            for engine in engines:
                profile = engine.cleanup_profile
                if profile not in cleaned:
                    cleaned[profile] = Path(folder) / f"{profile}.png"
                    _write_png(cleaned[profile], clean(image, profile).image)
                start = time.monotonic()
                try:
                    actual = engine.read(cleaned[profile]).text
                except Exception as error:
                    raise BenchmarkError(
                        f"{image_path.name}: engine {engine.name}: {error}"
                    ) from error
                total = totals[engine.name]
                total["seconds"] += time.monotonic() - start
                for key, parts in (("cer", _cer_parts), ("wer", _wer_parts)):
                    edits, length = parts(expected, actual)
                    total[key][0] += edits
                    total[key][1] += length
                total["pages"].append({"page": image_path.stem, "cer": cer(expected, actual)})
    return {
        name: {
            "pages": len(total["pages"]),
            "cer": round(_rate(*total["cer"]), 4),
            "wer": round(_rate(*total["wer"]), 4),
            "seconds_per_page": round(total["seconds"] / len(total["pages"]), 3),
            "worst_pages": sorted(total["pages"], key=lambda page: -page["cer"])[:WORST_PAGES],
        }
        for name, total in totals.items()
    }
