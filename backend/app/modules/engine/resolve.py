"""Group the results of the rules by school, and find the conflicts. Do not merge schools."""

import re
import uuid
from collections.abc import Collection, Iterable, Iterator, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from app.modules.engine.apply import Computed, RuleOutcome, Step, StepCheck
from app.modules.engine.computable import Coded
from app.modules.engine.select import LoadedBy
from app.modules.knowledge.types import NOT_STATED, STEP_LINES, StepBranch
from app.modules.search.normalize import text_key

REFERENCE_REMOVED = "reference removed"
_NOT = re.compile(r"^(?:do not|don t|never) ")


class Line(BaseModel):
    text: str
    label: Literal["TEXT", "COMMENTATOR", "INFERENCE"] = "INFERENCE"
    passage_item_id: uuid.UUID | None = None


class PassageOut(BaseModel):
    """A stored passage with its source. The fields are those of the quote answer."""

    item_id: uuid.UUID
    ref: str
    nameboard: dict[str, str]
    edition: dict[str, Any]
    padas: list[str]
    translation: dict[str, str] | None
    credits: dict[str, Any]
    page_images: list[str]
    page_numbers: list[int]


class StepOut(StepCheck):
    """A step of a procedure: the approved lines, and what the facts tell about them."""

    action: Line
    why: Line
    when: Line
    where: Line
    how: Line
    use: Line
    result: Line
    caution: Line
    # The decisions after the step, in the sequence of the rule.
    next: list[StepBranch] = []


Mark = Literal["update pending", "reference removed", "rule removed", "newer version"]


class RuleResult(BaseModel):
    item_id: uuid.UUID
    code: str
    version: int
    label: str
    school: str
    rule_type: str
    library: str
    outcome: RuleOutcome
    trace: list[Step] = []
    # The exception of the rule is true. A false condition alone does not set this flag.
    excluded: bool = False
    lines: dict[str, Line] = {}
    passages: list[PassageOut] = []
    computed: Computed | None = None
    note: str | None = None
    # The code and the values of `note`, for a text in a different language.
    note_code: Coded | None = None
    # The link through which the rule came. None: the search found the rule.
    loaded_by: LoadedBy | None = None
    # The rule comes from the file of the sample rules. No expert wrote it.
    is_sample: bool = False
    marks: list[Mark] = []
    # The codes of the rules that also apply and that are an exception to this rule.
    exceptions: list[str] = []
    # Only a procedure has these fields. `caution` is the fixed text, and not a line of a step.
    caution: str | None = None
    # The steps, the materials, and the purpose come only if the rule applies or is shown.
    purpose: Line | None = None
    materials: list[Line] = []
    steps: list[StepOut] = []

    def all_lines(self) -> Iterator[Line]:
        """Give each line that the answer shows, also those of the steps."""
        yield from self.lines.values()
        yield from self.procedure_lines()

    def procedure_lines(self) -> Iterator[Line]:
        """Give the purpose, the materials, and the lines of the steps."""
        if self.purpose is not None:
            yield self.purpose
        yield from self.materials
        for step in self.steps:
            for name in STEP_LINES:
                yield getattr(step, name)


ConflictKind = Literal["contradicts", "action"]


class Conflict(BaseModel):
    rule: str
    other_rule: str
    other_school: str
    # A released `contradicts` link, or one rule says to do what the other rule forbids.
    kind: ConflictKind


class SchoolGroup(BaseModel):
    school: str
    results: list[RuleResult]
    conflicts_with: list[Conflict]


def _actions(result: RuleResult) -> tuple[set[str], set[str]]:
    """Give the actions that a rule requires, and those that it forbids.

    A "do" line can forbid an action: "Do not lie." A "do not" line always forbids its action, with
    these words at its start or without them.
    """
    required: set[str] = set()
    forbidden: set[str] = set()
    for name in ("do", "do_not"):
        line = result.lines.get(name)
        if line is None or line.text in (NOT_STATED, REFERENCE_REMOVED):
            continue
        text = text_key(line.text)
        action = _NOT.sub("", text)
        if action:
            (required if name == "do" and action == text else forbidden).add(action)
    return required, forbidden


def _kind(
    first: RuleResult, second: RuleResult, contradictions: Collection[frozenset[uuid.UUID]]
) -> ConflictKind | None:
    if frozenset((first.item_id, second.item_id)) in contradictions:
        return "contradicts"
    (required, forbidden), (other_required, other_forbidden) = _actions(first), _actions(second)
    return "action" if required & other_forbidden or forbidden & other_required else None


def mark_exceptions(
    results: Sequence[RuleResult], links: Iterable[tuple[uuid.UUID, uuid.UUID]]
) -> None:
    """Give the general rule the code of each rule that is an exception to it.

    `links` has the ends of the released `exception_to` links: the exception, then the general
    rule. The two rules must apply. The function removes no rule.
    """
    active = {
        result.item_id: result
        for result in results
        if result.outcome == "applies" and "rule removed" not in result.marks
    }
    for special, general in links:
        if special in active and general in active:
            active[general].exceptions.append(active[special].code)


def resolve(
    results: Sequence[RuleResult],
    contradictions: Iterable[tuple[uuid.UUID, uuid.UUID]] = (),
) -> list[SchoolGroup]:
    """Give one group for each school, in the sequence of the results.

    Each of the two rules of a conflict stays. Only a rule that applies, or that is shown, can
    have a conflict. `contradictions` has the ends of the released `contradicts` links.
    """
    pairs = {frozenset(pair) for pair in contradictions}
    active = [result for result in results if result.outcome in ("applies", "shown_only")]
    groups: dict[str, SchoolGroup] = {}
    for result in results:
        group = groups.setdefault(
            result.school, SchoolGroup(school=result.school, results=[], conflicts_with=[])
        )
        group.results.append(result)
        for other in active if result in active else ():
            if other is not result and (kind := _kind(result, other, pairs)):
                group.conflicts_with.append(
                    Conflict(
                        rule=result.code,
                        other_rule=other.code,
                        other_school=other.school,
                        kind=kind,
                    )
                )
    return list(groups.values())
