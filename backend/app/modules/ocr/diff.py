import unicodedata
from dataclasses import dataclass

import numpy as np
from rapidfuzz import fuzz
from rapidfuzz.distance import Indel
from rapidfuzz.process import cdist

from app.modules.ocr.models import OcrRun

VIRAMA = "\u094d"
JOINERS = "\u200c\u200d"
# Two lines are a pair only if their similarity (0 to 100) is at least this number.
MIN_SIMILARITY = 40.0


@dataclass(frozen=True)
class Span:
    text: str
    same: bool


@dataclass(frozen=True)
class DiffRow:
    """One line of engine A and one line of engine B, or one line with no partner.

    The box is in pixels of the clean page image, not of the original image. It is the box of
    engine A. It is the box of engine B only if engine A has no line. The two profiles give
    images with the same size and the same position of the text, so the boxes do not differ.
    """

    line_a: str | None
    line_b: str | None
    box: list[int] | None
    spans_a: list[Span]
    spans_b: list[Span]


def _joins(previous: str, before: str, char: str) -> bool:
    """Tell if char is a part of the cluster that ends with previous."""
    if unicodedata.category(char).startswith("M") or char in JOINERS:
        return True
    if char in "\u0951\u0952" or "\u1cd0" <= char <= "\u1cff":
        return True
    # A letter after a virama is a part of the conjunct. A joiner can be between them.
    if unicodedata.category(char).startswith("L"):
        return previous == VIRAMA or (previous in JOINERS and before == VIRAMA)
    return False


def clusters(text: str) -> list[str]:
    """Split text in grapheme clusters: a base letter with its signs, and a conjunct as one."""
    result: list[str] = []
    for index, char in enumerate(text):
        if result and _joins(text[index - 1], text[index - 2] if index > 1 else "", char):
            result[-1] += char
        else:
            result.append(char)
    return result


def _align(a: list[str], b: list[str]) -> list[tuple[int | None, int | None]]:
    """Pair the lines by similarity. The order of the lines stays. The result has all lines."""
    if not a or not b:
        return [(i, None) for i in range(len(a))] + [(None, j) for j in range(len(b))]
    sim = cdist(a, b, scorer=fuzz.ratio, dtype=np.float32, workers=1)
    sim[sim < MIN_SIMILARITY] = 0
    best = np.zeros((len(a) + 1, len(b) + 1), dtype=np.float32)
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            best[i, j] = max(
                best[i - 1, j],
                best[i, j - 1],
                best[i - 1, j - 1] + sim[i - 1, j - 1] if sim[i - 1, j - 1] else 0,
            )
    pairs: list[tuple[int | None, int | None]] = []
    i, j = len(a), len(b)
    while i or j:
        if i and j and sim[i - 1, j - 1] and best[i, j] == best[i - 1, j - 1] + sim[i - 1, j - 1]:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i and (not j or best[i, j] == best[i - 1, j]):
            pairs.append((i - 1, None))
            i -= 1
        else:
            pairs.append((None, j - 1))
            j -= 1
    return pairs[::-1]


def _spans(a: str, b: str) -> tuple[list[Span], list[Span]]:
    ca, cb = clusters(a), clusters(b)
    spans_a: list[Span] = []
    spans_b: list[Span] = []
    for op in Indel.opcodes(ca, cb):
        same = op.tag == "equal"
        if op.src_end > op.src_start:
            spans_a.append(Span("".join(ca[op.src_start : op.src_end]), same))
        if op.dest_end > op.dest_start:
            spans_b.append(Span("".join(cb[op.dest_start : op.dest_end]), same))
    return spans_a, spans_b


def diff_runs(a: OcrRun, b: OcrRun) -> list[DiffRow]:
    """Compare the lines of two runs. Compare by grapheme cluster, not by code point."""
    lines_a, lines_b = a.lines, b.lines
    rows: list[DiffRow] = []
    for i, j in _align([x["text"] for x in lines_a], [x["text"] for x in lines_b]):
        line_a = lines_a[i] if i is not None else None
        line_b = lines_b[j] if j is not None else None
        text_a = line_a["text"] if line_a else None
        text_b = line_b["text"] if line_b else None
        if text_a is not None and text_b is not None:
            spans_a, spans_b = _spans(text_a, text_b)
        else:
            spans_a = [Span(text_a, False)] if text_a else []
            spans_b = [Span(text_b, False)] if text_b else []
        source = line_a or line_b
        box = [int(v) for v in source["box"]] if source else None
        rows.append(DiffRow(text_a, text_b, box, spans_a, spans_b))
    return rows


def agreement(rows: list[DiffRow]) -> float:
    """Give 2 x equal clusters / (clusters of A + clusters of B). Two empty runs give 1.0."""
    total = equal = 0
    for row in rows:
        for spans in (row.spans_a, row.spans_b):
            for span in spans:
                count = len(clusters(span.text))
                total += count
                equal += count if span.same else 0
    return equal / total if total else 1.0
