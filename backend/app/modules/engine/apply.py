"""Examine one rule with the facts. This module uses no database and no LLM."""

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel

from app.errors import AppError
from app.modules.engine.computable import Coded, get_computable, run_computable
from app.modules.engine.conditions import Outcome, evaluate
from app.modules.knowledge.types import NOT_STATED

RuleOutcome = Literal["applies", "does_not_apply", "needs_facts", "shown_only"]
Part = Literal["condition", "exception"]


class Step(BaseModel):
    """One comparison of the condition or of the exception of a rule."""

    part: Part
    path: str
    op: str
    fact: str
    # The value in the rule, and the value that the user gave.
    expected: Any
    given: Any
    value: Literal["true", "false", "unknown"]
    reason: str | None


class Computed(BaseModel):
    id: str
    version: int
    # An exact number: a whole number or a fraction, for example "7/2".
    value: str
    steps: list[str]
    unit_note: str
    # The codes and the values of these texts, for a text in a different language. An answer from
    # before these fields has no codes.
    step_codes: list[Coded] = []
    unit_note_code: str | None = None


class Check(BaseModel):
    outcome: RuleOutcome
    trace: list[Step] = []
    # The exception is true. Then the reader must see its text (Ruling K52).
    excluded: bool = False
    # The names of the facts that the engine must ask for.
    ask: list[str] = []
    computed: Computed | None = None
    # Why a computable rule refused a value, or why the code cannot examine a rule.
    note: str | None = None
    note_code: Coded | None = None


def _steps(part: Part, outcome: Outcome, facts: dict[str, Any]) -> list[Step]:
    return [
        Step(
            part=part,
            path=step.path,
            op=step.op,
            fact=step.fact,
            expected=step.expected,
            given=facts.get(step.fact),
            value=step.value,
            reason=step.reason,
        )
        for step in outcome.trace
    ]


def _only_texts(data: Mapping[str, Any]) -> tuple[str | None, Coded | None]:
    """Tell which parts of a rule have a text and no expression."""
    parts = [
        part
        for part in ("condition", "exception")
        if data.get(f"{part}_expr") is None
        and (data.get(part) or {}).get("text", "").strip() not in ("", NOT_STATED)
    ]
    if not parts:
        return None, None
    names = " and the ".join(parts)
    text = f"The application cannot examine the {names} of this rule. Read the text."
    return text, Coded(code="text_not_examined", values={"parts": parts})


def apply_rule(data: Mapping[str, Any], facts: dict[str, Any]) -> Check:
    """Tell if a rule applies: its condition is true, and its exception is false.

    A fact that is missing, or that has a wrong type, is never false. The rule then needs it.
    An interpretive rule is only shown. A false condition or a true exception excludes each other
    rule (Ruling K46). Then a rule is only shown if its condition or its exception is only a text,
    because the code cannot examine it (Ruling K43). The same is true for a conditional rule with
    no condition.
    """
    if data["rule_type"] == "INTERPRETIVE":
        return Check(outcome="shown_only")
    condition, exception = data.get("condition_expr"), data.get("exception_expr")
    trace: list[Step] = []
    values = {"condition": "true", "exception": "false"}
    parts: tuple[tuple[Part, Any], ...] = (("condition", condition), ("exception", exception))
    for part, expr in parts:
        if expr is not None:
            found = evaluate(expr, facts)
            values[part] = found.value
            trace += _steps(part, found, facts)
    if values["condition"] == "false" or values["exception"] == "true":
        excluded = values["exception"] == "true"
        return Check(outcome="does_not_apply", trace=trace, excluded=excluded)
    note, code = _only_texts(data)
    if note or (data["rule_type"] == "CONDITIONAL" and condition is None):
        return Check(outcome="shown_only", trace=trace, note=note, note_code=code)
    ask = [
        step.fact for step in trace if values[step.part] == "unknown" and step.value == "unknown"
    ]
    if data["rule_type"] == "COMPUTABLE":
        return _calculate(data, facts, trace, ask)
    return _result(trace, ask)


def _result(
    trace: list[Step],
    ask: list[str],
    computed: Computed | None = None,
    note: str | None = None,
    note_code: Coded | None = None,
) -> Check:
    ask = list(dict.fromkeys(ask))
    outcome: RuleOutcome = "needs_facts" if ask else "applies"
    return Check(
        outcome=outcome, trace=trace, ask=ask, computed=computed, note=note, note_code=note_code
    )


def _calculate(
    data: Mapping[str, Any], facts: dict[str, Any], trace: list[Step], ask: list[str]
) -> Check:
    """Run the function of a computable rule, if no fact is missing."""
    rule = get_computable(data.get("computable_id") or "")
    if rule is None:
        return Check(outcome="shown_only", trace=trace)
    try:
        found = run_computable(rule.id, rule.version, facts)
    except AppError as error:
        if error.code not in ("computable_bad_input", "computable_zero_divisor") or not error.extra:
            raise
        fields = error.extra["fields"]
        code = Coded(code=error.code, values={"fields": fields})
        return _result(trace, ask + fields, note=error.message, note_code=code)
    if isinstance(found, list):
        return _result(trace, ask + found)
    if ask:
        return _result(trace, ask)
    computed = Computed(
        id=rule.id,
        version=rule.version,
        value=str(found.value),
        steps=found.steps,
        unit_note=rule.unit_note,
        step_codes=found.step_codes,
        unit_note_code=rule.unit_note_code,
    )
    return _result(trace, [], computed)
