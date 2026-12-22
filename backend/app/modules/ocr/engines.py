"""The OCR engines. A developer adds an engine with one class and one setting."""

import os
import signal
import subprocess
from dataclasses import dataclass
from functools import cached_property
from importlib import import_module
from pathlib import Path
from typing import Protocol, get_args, runtime_checkable

from app.modules.ocr.cleanup import Profile

MAX_SECONDS: float = 120
# The system or a person sends these signals. A page does not cause them.
STOP_SIGNALS = (signal.SIGKILL, signal.SIGTERM, signal.SIGINT)
TSV_HEADER = [
    *("level", "page_num", "block_num", "par_num", "line_num", "word_num"),
    *("left", "top", "width", "height", "conf", "text"),
]


class EngineError(Exception):
    """The page is the cause of the problem. A second try cannot correct it."""


@dataclass(frozen=True)
class OcrLine:
    text: str
    # From 0 to 1.
    confidence: float
    # Left, top, width, and height in pixels of the image that the engine reads.
    box: tuple[int, int, int, int]


@dataclass(frozen=True)
class OcrResult:
    """The lines of a page from top to bottom. A blank page has no text and no lines."""

    text: str
    confidence: float
    lines: list[OcrLine]


@runtime_checkable
class OcrEngine(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str:
        """The job reads this before the cleanup. Raise an error if the engine cannot work."""
        ...

    @property
    def cleanup_profile(self) -> Profile: ...

    def read(self, image_path: Path) -> OcrResult: ...


def parse_tsv(data: str) -> OcrResult:
    """Read the TSV output of Tesseract. A row of level 4 is a line. A row of level 5 is a word.

    A blank page has a header and no words. Output without the header is an error.
    """
    boxes: dict[tuple[str, ...], tuple[int, int, int, int]] = {}
    words: dict[tuple[str, ...], list[tuple[str, float]]] = {}
    # Do not use splitlines(), because it also divides the text at other characters.
    header, *rows = data.split("\n")
    if header.rstrip("\r").split("\t") != TSV_HEADER:
        raise RuntimeError("The output of Tesseract is not a TSV table.")
    for row in rows:
        cells = row.rstrip("\r").split("\t", 11)
        if len(cells) < 12:
            continue
        line = tuple(cells[1:5])
        if cells[0] == "4":
            left, top, width, height = map(int, cells[6:10])
            boxes[line] = (left, top, width, height)
        elif cells[0] == "5" and cells[11].strip():
            words.setdefault(line, []).append((cells[11].strip(), float(cells[10]) / 100))
    lines = [
        OcrLine(" ".join(text for text, _ in found), _mean(found), boxes[line])
        for line, found in words.items()
    ]
    everything = [word for found in words.values() for word in found]
    return OcrResult("\n".join(line.text for line in lines), _mean(everything), lines)


def _mean(words: list[tuple[str, float]]) -> float:
    return round(sum(confidence for _, confidence in words) / len(words), 4) if words else 0.0


@dataclass
class TesseractEngine:
    name: str
    languages: str
    psm: int
    cleanup_profile: Profile

    @cached_property
    def version(self) -> str:
        version = self._run("--version").split("\n", 1)[0].strip()
        installed = self._run("--list-langs").split()
        missing = [name for name in self.languages.split("+") if name not in installed]
        if missing:
            raise RuntimeError(f"Tesseract has no data for a language: {', '.join(missing)}")
        return version

    def read(self, image_path: Path) -> OcrResult:
        options = ("stdout", "-l", self.languages, "--psm", str(self.psm), "tsv")
        return parse_tsv(self._run(str(image_path), *options))

    def _run(self, *arguments: str) -> str:
        # The program gets no secrets. It uses one thread, because the computer does other work.
        environment = {"PATH": os.environ.get("PATH", os.defpath), "OMP_THREAD_LIMIT": "1"}
        command = ["tesseract", *arguments]
        try:
            result = subprocess.run(
                command, env=environment, capture_output=True, timeout=MAX_SECONDS
            )
        except subprocess.TimeoutExpired as error:
            raise EngineError(
                f"Tesseract needs more than {MAX_SECONDS:g} seconds for the page."
            ) from error
        except FileNotFoundError as error:
            raise RuntimeError("The program tesseract is not installed.") from error
        if result.returncode < 0:
            name = signal.Signals(-result.returncode).name
            if -result.returncode in STOP_SIGNALS:
                raise RuntimeError(f"The system stopped the program tesseract ({name}).")
            raise EngineError(f"Tesseract cannot read the page. The program crashed ({name}).")
        message = result.stderr.decode(errors="replace").strip()
        if result.returncode > 0:
            raise RuntimeError(f"Tesseract gave an error: {message[-1000:]}")
        # With one missing language, Tesseract uses the other ones and gives the exit code 0.
        lost = [row for row in message.split("\n") if "Failed loading language" in row]
        if lost:
            raise RuntimeError(f"Tesseract has no data for a language. {' '.join(lost)}")
        return result.stdout.decode(errors="replace")


# The languages come from the plan. The cleanup is different, so the two results are independent.
tesseract_a = TesseractEngine("tesseract_a", "script/Devanagari+san+hin+eng", 3, "a")
tesseract_b = TesseractEngine("tesseract_b", "san+hin+eng", 3, "b")


def load_engine(path: str) -> OcrEngine:
    """Give the engine that a setting names, for example app.modules.ocr.engines:tesseract_a."""
    problem = f"The OCR engine {path!r} in the settings is not correct"
    module, colon, name = path.partition(":")
    if not (module and colon and name):
        raise ValueError(f"{problem}. Write it as module:name.")
    try:
        engine = getattr(import_module(module), name)
    except (ImportError, AttributeError) as error:
        raise ValueError(f"{problem}. {error}") from error
    if not isinstance(engine, OcrEngine):
        raise ValueError(f"{problem}. The object is not an OCR engine.")
    if engine.cleanup_profile not in get_args(Profile):
        raise ValueError(f"{problem}. Its cleanup_profile is not a or b.")
    return engine
