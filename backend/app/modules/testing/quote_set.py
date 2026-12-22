from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.modules.quote.service import check_quote
from app.modules.search.embed import Embedder


@dataclass(frozen=True)
class QuoteSetReport:
    total: int
    false_found: int
    located: int
    real_quotes: int
    located_rate: float
    # The cases that needed the meaning search while the embedder gave no answer.
    semantic_skipped: int
    # Each case with a reason: false_found, not_located, or verdict_differs.
    failures: list[dict[str, Any]]


def run_quote_set(
    session: Session, cases: list[dict[str, Any]], embedder: Embedder
) -> QuoteSetReport:
    """Check each case and count the results. A case with an expected_ref is a real quote."""
    false_found = located = real_quotes = semantic_skipped = 0
    failures = []
    for case in cases:
        result = check_quote(session, case["input"], embedder)
        refs = [match.passage.ref for match in result.all_results]
        ref = case["expected_ref"]
        reasons = []
        if result.verdict == "found" and (case["expected"] == "not_found" or ref not in refs):
            false_found += 1
            reasons.append("false_found")
        if ref is not None:
            real_quotes += 1
            if ref in refs and result.verdict != "not_found":
                located += 1
            else:
                reasons.append("not_located")
        if result.verdict != case["expected"]:
            reasons.append("verdict_differs")
        if result.semantic_skipped:
            semantic_skipped += 1
            reasons.append("semantic_skipped")
        if reasons:
            failures.append({**case, "verdict": result.verdict, "refs": refs, "reasons": reasons})
    return QuoteSetReport(
        total=len(cases),
        false_found=false_found,
        located=located,
        real_quotes=real_quotes,
        located_rate=located / real_quotes if real_quotes else 0.0,
        semantic_skipped=semantic_skipped,
        failures=failures,
    )
