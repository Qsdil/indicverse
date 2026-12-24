"""The data of each node type. The column `data` of a node has this form."""

import math
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.modules.engine.computable import get_computable
from app.modules.engine.computable.registry import MAX_DIGITS
from app.modules.engine.conditions import MAX_FACT_NAME, FactKind, fact_kinds
from app.modules.texts.importer import NoNul, Text

NOT_STATED = "Not stated"
# The maximum length of a text fact of a user.
MAX_FACT_TEXT = 500
# A whole number of a user has at most 30 digits, as in the computable rules.
MAX_NUMBER = 10**MAX_DIGITS
# The fields of a rule and of a claim that have lines.
LineText = Annotated[Text, Field(max_length=10_000)]


def is_storable(value: str) -> bool:
    """Tell if the database can store the text: no NUL, and no lone surrogate."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\x00" not in value


def _storable(value: str) -> str:
    if not is_storable(value):
        raise ValueError("The text has a character that the database cannot store.")
    return value


Storable = AfterValidator(_storable)


class _Model(BaseModel):
    """Refuse an unknown key, for example a key with a typing error."""

    model_config = ConfigDict(extra="forbid")


class Line(_Model):
    text: LineText = NOT_STATED
    label: Literal["TEXT", "COMMENTATOR", "INFERENCE"] = "INFERENCE"
    passage_item_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _text_has_a_passage(self) -> Self:
        if self.label == "TEXT" and self.passage_item_id is None:
            raise ValueError("A TEXT line needs a passage_item_id.")
        return self


class NodeData(_Model):
    note: Line = Line()


class SourceData(NodeData):
    pass


class PassageData(NodeData):
    pass


class WordData(NodeData):
    pass


class SenseData(NodeData):
    pass


class EntityData(NodeData):
    pass


class PrincipleData(NodeData):
    pass


class ProblemData(NodeData):
    pass


class IdeaData(NodeData):
    pass


class QuestionData(NodeData):
    pass


class ShelfData(NodeData):
    pass


class ClaimData(_Model):
    what: Line = Line()
    why: Line = Line()
    how: Line = Line()
    when: Line = Line()
    where: Line = Line()
    who: Line = Line()
    do: Line = Line()
    do_not: Line = Line()
    condition: Line = Line()
    exception: Line = Line()
    voice: Line = Line()
    reference: Line = Line()
    # Each group is a list of passage item ids. All passages of one group are necessary. The groups
    # are alternatives. The number of a group is its position, from 1.
    evidence_groups: list[Annotated[list[uuid.UUID], Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=50
    )


_Choice = Annotated[NoNul, Field(min_length=1, max_length=MAX_FACT_TEXT)]


class NeededFact(_Model):
    """A fact that a rule needs. The kind and the choices give the form of the question."""

    name: Annotated[NoNul, Field(min_length=1, max_length=MAX_FACT_NAME)]
    kind: FactKind = "text"
    choices: list[_Choice] = Field(default_factory=list, max_length=50)
    # The question for the user. Without it, the engine uses a fixed text with the name.
    question_en: _Choice | None = None
    question_hi: _Choice | None = None

    @model_validator(mode="after")
    def _choices_are_texts(self) -> Self:
        if self.choices and self.kind != "text":
            raise ValueError("Only a text fact can have choices.")
        return self


RuleType = Literal["COMPUTABLE", "CONDITIONAL", "INTERPRETIVE", "PROCEDURE"]
MAX_STEPS = 100
# The reference to a computable function: `id` or `id@version`. With no version, it is version 1.
ComputableId = Annotated[NoNul, Field(max_length=200)]


class StepBranch(_Model):
    """A decision after a step. The first true condition gives the next step."""

    condition_expr: dict[str, Any]
    go_to: str


class ProcedureStep(_Model):
    # The place of a line has the id, for example `steps.heat.why`. So the id has no full stop.
    id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,50}$")]
    action: Line
    why: Line = Line()
    when: Line = Line()
    where: Line = Line()
    how: Line = Line()
    use: Line = Line()
    result: Line = Line()
    caution: Line = Line()
    computable_id: ComputableId | None = None
    # With no true condition, the next step of the list follows.
    next: list[StepBranch] = Field(default_factory=list, max_length=50)


# The lines of a step, in the sequence of the answer.
STEP_LINES = ("action", "why", "when", "where", "how", "use", "result", "caution")


class RuleData(ClaimData):
    rule_type: RuleType
    school: LineText = NOT_STATED
    # A rule always has a high risk.
    risk: Literal["high"] = "high"
    # engine/conditions.py gives the form of an expression. The service examines it.
    condition_expr: dict[str, Any] | None = None
    exception_expr: dict[str, Any] | None = None
    # The function of a COMPUTABLE rule.
    computable_id: ComputableId | None = None
    # A text is only the name of a text fact with no choices.
    needed_facts: list[
        Annotated[NoNul, Field(min_length=1, max_length=MAX_FACT_NAME)] | NeededFact
    ] = Field(default_factory=list, max_length=200)
    # Only a PROCEDURE has these fields. The service examines them.
    purpose: Line = Line()
    materials: list[Line] = Field(default_factory=list, max_length=100)
    steps: list[ProcedureStep] = Field(default_factory=list, max_length=MAX_STEPS)


def map_lines(
    data: Mapping[str, Any], change: Callable[[str, dict[str, Any]], dict[str, Any]]
) -> dict[str, Any]:
    """Give the data of an item with a change of each line, also in the materials and the steps.

    `change` gets the place of the line: `what`, `materials.1`, or `steps.<id>.why`. It gets each
    object of the data, for example also a condition. The function accepts a wrong form.
    """

    def changed(value: Any, place: str) -> Any:
        return change(place, value) if isinstance(value, dict) else value

    def changed_step(step: Any) -> Any:
        if not isinstance(step, dict):
            return step
        return {
            name: changed(value, f"steps.{step.get('id')}.{name}") for name, value in step.items()
        }

    result = {name: changed(value, name) for name, value in data.items()}
    if isinstance(data.get("materials"), list):
        result["materials"] = [
            changed(line, f"materials.{number}")
            for number, line in enumerate(data["materials"], start=1)
        ]
    if isinstance(data.get("steps"), list):
        result["steps"] = [changed_step(step) for step in data["steps"]]
    return result


def item_lines(data: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Give each line of an item by its place, as in map_lines."""
    found: dict[str, dict[str, Any]] = {}

    def keep(place: str, line: dict[str, Any]) -> dict[str, Any]:
        if "text" in line:
            found[place] = line
        return line

    map_lines(data, keep)
    return found


def rule_exprs(data: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """Give each condition of a rule: its condition, its exception, and those of its steps."""
    for field in ("condition_expr", "exception_expr"):
        if data.get(field):
            yield data[field]
    for step in data.get("steps", []):
        for branch in step.get("next", []):
            yield branch["condition_expr"]


def rule_facts(data: Mapping[str, Any]) -> dict[str, NeededFact | None]:
    """Give the facts that a rule uses, by name. None: the rule gives only the name.

    A condition also uses facts, and it shows the kind of a fact that has only a name.
    The inputs of a computable rule are numbers. The steps of a procedure also use facts.
    """
    facts: dict[str, NeededFact | None] = {}
    for item in data.get("needed_facts", []):
        if isinstance(item, str):
            facts.setdefault(item, None)
        else:
            fact = NeededFact.model_validate(item)
            facts[fact.name] = fact
    for expr in rule_exprs(data):
        for name, kind in fact_kinds(expr).items():
            if facts.get(name) is None:
                facts[name] = NeededFact(name=name, kind=kind)
    for part in (data, *data.get("steps", [])):
        function = get_computable(part.get("computable_id") or "")
        for name in function.input_names if function else ():
            if facts.get(name) is None:
                facts[name] = NeededFact(name=name, kind="number")
    return facts


def merge_facts(
    rules: Iterable[Mapping[str, NeededFact | None]],
) -> dict[str, NeededFact | None]:
    """Join the facts of rules. The first rule has priority for the kind and the question.

    The choices of all the rules are permitted. A rule with no choices permits each text.
    """
    merged: dict[str, NeededFact | None] = {}
    for facts in rules:
        for name, fact in facts.items():
            old = merged.get(name)
            if old is None or fact is None:
                merged[name] = old or fact
            elif old.kind == fact.kind:
                both = old.choices and fact.choices
                merged[name] = old.model_copy(
                    update={
                        "choices": list(dict.fromkeys(old.choices + fact.choices)) if both else [],
                        "question_en": old.question_en or fact.question_en,
                        "question_hi": old.question_hi or fact.question_hi,
                    }
                )
    return merged


def is_fact_text(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_FACT_TEXT and is_storable(value)


def fits(value: Any, fact: NeededFact | None) -> bool:
    """Tell if a value has the kind and one of the choices of a fact."""
    if isinstance(value, bool):
        return fact is None or fact.kind == "bool"
    if isinstance(value, int | float):
        if fact is not None and fact.kind != "number":
            return False
        # An int is always finite. isfinite refuses a very large int with an error.
        return abs(value) < MAX_NUMBER if isinstance(value, int) else math.isfinite(value)
    if not is_fact_text(value) or value == NOT_STATED:
        return False
    return fact is None or (fact.kind == "text" and (not fact.choices or value in fact.choices))


DATA_MODELS: dict[str, type[BaseModel]] = {
    "source": SourceData,
    "passage": PassageData,
    "word": WordData,
    "sense": SenseData,
    "entity": EntityData,
    "claim": ClaimData,
    "rule": RuleData,
    "principle": PrincipleData,
    "problem": ProblemData,
    "idea": IdeaData,
    "question": QuestionData,
    "shelf": ShelfData,
}
