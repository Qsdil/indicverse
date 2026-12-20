"""Measure the meaning search, to select the limit quote.semantic_min (m123)."""

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.modules.quote.params import get_params
from app.modules.quote.service import CLOSE_LIMIT, nearest_texts
from app.modules.search.embed import BATCH_SIZE, Embedder


class NoVectorsError(Exception):
    """The public texts have no embeddings, so a measurement is not possible."""


@dataclass(frozen=True)
class SemanticReport:
    paraphrases: int
    misattributed: int
    # The number of paraphrases for which the correct verse is the nearest verse.
    nearest_is_correct: int
    highest_misattributed: float | None
    # The results with the present limit.
    limit_now: float
    located_now: int
    misattributed_now: int
    # The lowest limit, in steps of 0.01, that locates no misattributed quote of this set.
    lowest_safe_limit: float
    located_at_safe_limit: int
    # For each case: the nearest verse, and the similarity of the correct verse. The second value
    # is None if the correct verse is not in the results that the public page can show.
    cases: list[dict[str, Any]]


def _measure_case(session: Session, case: dict[str, Any], vector: list[float]) -> dict[str, Any]:
    best: dict[str, float] = {}
    for near in nearest_texts(session, vector):
        best[near.passage.ref] = max(near.similarity, best.get(near.passage.ref, -1.0))
    if not best:
        raise NoVectorsError
    shown = sorted(best, key=lambda ref: -best[ref])[:CLOSE_LIMIT]
    expected = case["expected_ref"]
    return {
        "id": case["id"],
        "expected_ref": expected,
        "similarity": best[expected] if expected in shown else None,
        "best_ref": shown[0],
        "best_similarity": best[shown[0]],
    }


def measure_semantic(
    session: Session, cases: list[dict[str, Any]], embedder: Embedder
) -> SemanticReport:
    """Measure only the meaning search. The character steps can locate more of the quotes.

    A case with an expected_ref is a paraphrase. Each other case is a misattributed quote.
    """
    measured = []
    for start in range(0, len(cases), BATCH_SIZE):
        batch = cases[start : start + BATCH_SIZE]
        vectors = embedder.embed([case["input"] for case in batch])
        measured += [
            _measure_case(session, case, vector)
            for case, vector in zip(batch, vectors, strict=True)
        ]
    real = [case for case in measured if case["expected_ref"] is not None]
    wrong = [case["best_similarity"] for case in measured if case["expected_ref"] is None]

    def located(limit: float) -> int:
        return sum(c["similarity"] is not None and c["similarity"] >= limit for c in real)

    limit_now = get_params(session).semantic_min
    highest = max(wrong, default=None)
    safe = 0.0 if highest is None else (math.floor(highest * 100) + 1) / 100
    return SemanticReport(
        paraphrases=len(real),
        misattributed=len(wrong),
        nearest_is_correct=sum(case["best_ref"] == case["expected_ref"] for case in real),
        highest_misattributed=highest,
        limit_now=limit_now,
        located_now=located(limit_now),
        misattributed_now=sum(value >= limit_now for value in wrong),
        lowest_safe_limit=safe,
        located_at_safe_limit=located(safe),
        cases=measured,
    )
