"""The data of each node type. The column `data` of a node has this form."""

import uuid
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.modules.texts.importer import NoNul, Text

NOT_STATED = "Not stated"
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


class RuleData(ClaimData):
    rule_type: Literal["COMPUTABLE", "CONDITIONAL", "INTERPRETIVE"]
    school: LineText = NOT_STATED
    # A rule always has a high risk.
    risk: Literal["high"] = "high"
    # engine/conditions.py gives the form of an expression. The service examines it.
    condition_expr: dict[str, Any] | None = None
    exception_expr: dict[str, Any] | None = None
    computable_id: Annotated[NoNul, Field(max_length=200)] | None = None
    needed_facts: list[Annotated[NoNul, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=200
    )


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
