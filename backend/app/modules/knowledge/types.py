"""The data of each node type. The column `data` of a node has this form."""

import math
import uuid
from collections.abc import Iterable, Mapping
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


class RuleData(ClaimData):
    rule_type: Literal["COMPUTABLE", "CONDITIONAL", "INTERPRETIVE"]
    school: LineText = NOT_STATED
    # A rule always has a high risk.
    risk: Literal["high"] = "high"
    # engine/conditions.py gives the form of an expression. The service examines it.
    condition_expr: dict[str, Any] | None = None
    exception_expr: dict[str, Any] | None = None
    # The function of a COMPUTABLE rule: `id` or `id@version`. With no version, it is version 1.
    computable_id: Annotated[NoNul, Field(max_length=200)] | None = None
    # A text is only the name of a text fact with no choices.
    needed_facts: list[
        Annotated[NoNul, Field(min_length=1, max_length=MAX_FACT_NAME)] | NeededFact
    ] = Field(default_factory=list, max_length=200)


def rule_facts(data: Mapping[str, Any]) -> dict[str, NeededFact | None]:
    """Give the facts that a rule uses, by name. None: the rule gives only the name.

    A condition also uses facts, and it shows the kind of a fact that has only a name.
    The inputs of a computable rule are numbers.
    """
    facts: dict[str, NeededFact | None] = {}
    for item in data.get("needed_facts", []):
        if isinstance(item, str):
            facts.setdefault(item, None)
        else:
            fact = NeededFact.model_validate(item)
            facts[fact.name] = fact
    for field in ("condition_expr", "exception_expr"):
        for name, kind in fact_kinds(data[field]).items() if data.get(field) else ():
            if facts.get(name) is None:
                facts[name] = NeededFact(name=name, kind=kind)
    function = get_computable(data.get("computable_id") or "")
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
