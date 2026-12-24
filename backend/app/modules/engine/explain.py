"""Let the LLM put a finished result into words. The LLM decides nothing.

The LLM gets the lines of the rules that apply and the references. It gets no verse and no query.
The guards remove a sentence with the text of a source or with a new number.
"""

import json
import logging
import re
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from app.modules.engine.answers import Answer, Statement
from app.modules.engine.resolve import REFERENCE_REMOVED, RuleResult, SchoolGroup
from app.modules.engine.situation import TEXT_FIELDS
from app.modules.knowledge.types import NOT_STATED
from app.modules.llm.client import LlmClient, LlmError, load_prompt
from app.modules.llm.guards import guard_source_text, has_source_text

log = logging.getLogger(__name__)

# The local LLM reads a short text better, and it needs less time. The best rules come first.
MAX_RULES = 5
MAX_SENTENCES = 8
MAX_SENTENCE = 1000
LINES = ("what", "why", "how", "do", "do_not", "exception")
# A reference, for example 2.47, is one number.
_NUMBER = re.compile(r"\d+(?:[.:/,]\d+)*")


class _Sentence(BaseModel):
    text: str
    rules: list[str] = []


class _Explanation(BaseModel):
    sentences: list[_Sentence]


def _numbers(text: str) -> set[str]:
    # int makes one form of Devanagari digits and of usual digits.
    return {
        ".".join(str(int(part)) for part in re.split(r"[.:/,]", number))
        for number in _NUMBER.findall(text)
    }


def _for_llm(result: RuleResult) -> dict[str, Any]:
    """Give the data of one rule. A line that quotes a source stays out."""
    lines = {
        name: result.lines[name].text
        for name in LINES
        if result.lines[name].text not in (NOT_STATED, REFERENCE_REMOVED)
        and not has_source_text(result.lines[name].text)
    }
    data: dict[str, Any] = {
        "school": result.school,
        "lines": lines,
        "references": [passage.ref for passage in result.passages],
    }
    if result.computed is not None:
        data["computed"] = {"value": result.computed.value, "steps": result.computed.steps}
    return data


def _to_explain(groups: Sequence[SchoolGroup]) -> list[RuleResult]:
    """Select the rules for the LLM, in the sequence of the answer (Ruling K85).

    A rule comes only with each rule that is an exception to it or contradicts it, if that rule
    also applies. So the words of the LLM cannot show a rule as valid without its exception. The
    rules with such a rule come first. If a rule does not fit with all of them, it stays out.
    The LLM never gets a procedure, so it cannot tell a step in different words. Thus a rule also
    stays out if it needs a procedure.
    """
    applied = [
        result
        for group in groups
        for result in group.results
        if result.outcome == "applies" and "rule removed" not in result.marks
    ]
    changes = {result.code: set(result.exceptions) for result in applied}
    for group in groups:
        for conflict in group.conflicts_with:
            if conflict.kind == "contradicts" and {conflict.rule, conflict.other_rule} <= set(
                changes
            ):
                changes[conflict.rule].add(conflict.other_rule)

    def needed(code: str) -> set[str]:
        found: set[str] = set()
        pending = [code]
        while pending:
            if (name := pending.pop()) not in found:
                found.add(name)
                pending += changes[name]
        return found

    if large := sum(len(needed(code)) > MAX_RULES for code in changes):
        log.warning("explain.rules_left_out count=%d", large)
    procedures = {result.code for result in applied if result.rule_type == "PROCEDURE"}
    chosen: set[str] = set()
    for result in sorted(applied, key=lambda result: not changes[result.code]):
        together = chosen | needed(result.code)
        if len(together) <= MAX_RULES and not together & procedures:
            chosen = together
    return [result for result in applied if result.code in chosen]


def explain(answer: Answer, llm: LlmClient) -> list[Statement]:
    """Give the sentences of the LLM about the rules that apply. No sentence is also an answer."""
    applied = _to_explain(answer.groups)
    if not applied:
        return []
    results = {result.code: _for_llm(result) for result in applied}
    for result in applied:
        if known := [code for code in result.exceptions if code in results]:
            results[result.code]["exceptions"] = known
    disagree = [
        sorted((conflict.rule, conflict.other_rule))
        for group in answer.groups
        for conflict in group.conflicts_with
        if conflict.rule in results and conflict.other_rule in results
    ]
    data = {
        "language": answer.language,
        "situation": {
            name: value
            for name in TEXT_FIELDS
            if (value := getattr(answer.facts, name)) != NOT_STATED
        },
        "results": [{"rule": code, **result} for code, result in results.items()],
        "disagree": sorted({(first, second) for first, second in disagree}),
    }
    try:
        reply = llm.complete_json(load_prompt("explain"), data, _Explanation)
    except LlmError:
        return []
    return _checked(reply.sentences, applied, results)


def _checked(
    sentences: Sequence[_Sentence], applied: Sequence[RuleResult], results: dict[str, Any]
) -> list[Statement]:
    verses = [" ".join(passage.padas) for result in applied for passage in result.passages]
    numbers = _numbers(json.dumps(results, ensure_ascii=False)) if results else set()
    found = []
    for sentence in sentences[:MAX_SENTENCES]:
        text = sentence.text.strip()
        if not text or len(text) > MAX_SENTENCE:
            continue
        if guard_source_text(text, verses).removed or _numbers(text) - numbers:
            log.warning("explain.sentence_removed length=%d", len(text))
            continue
        sources = [code for code in dict.fromkeys(sentence.rules) if code in results]
        # The words can leave out an exception. So the sentence names it (Ruling K85).
        for code in sources:
            sources += [e for e in results[code].get("exceptions", ()) if e not in sources]
        # The LLM selects the codes, and no person approved its words (Ruling K45).
        found.append(Statement(text=text, label="INFERENCE", sources=sources, origin="llm"))
    return found
