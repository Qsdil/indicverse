"""Change the description of a situation into facts, and keep it for its user.

The output of the LLM is not trusted. Only the fixed fields and the fact names of rules stay.
The user confirms the facts before each run. A situation is personal data: it is not logged.
"""

import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, WithJsonSchema
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.engine.conditions import FactKind
from app.modules.engine.models import Situation
from app.modules.engine.select import Candidate, check_query, eligible_rules
from app.modules.knowledge.types import (
    NOT_STATED,
    NeededFact,
    fits,
    is_fact_text,
    merge_facts,
    rule_facts,
)
from app.modules.llm.client import LlmClient, LlmError, load_prompt

Language = Literal["en", "hi"]
LANGUAGES = get_args(Language)
TEXT_FIELDS = ("who", "goal", "limits", "time", "place")


class Facts(BaseModel):
    who: str = NOT_STATED
    goal: str = NOT_STATED
    limits: str = NOT_STATED
    time: str = NOT_STATED
    place: str = NOT_STATED
    values: dict[str, bool | int | float | str] = {}


class FactQuestion(BaseModel):
    name: str
    question: str
    kind: FactKind
    choices: list[str]


# The schema guides the LLM. The check accepts all values, so that one wrong value does not
# remove the other facts.
_Text = Annotated[Any, WithJsonSchema({"type": "string"})]
_Values = Annotated[
    Any,
    WithJsonSchema(
        {"type": "object", "additionalProperties": {"type": ["string", "number", "boolean"]}}
    ),
]


class _LlmFacts(BaseModel):
    who: _Text = NOT_STATED
    goal: _Text = NOT_STATED
    limits: _Text = NOT_STATED
    time: _Text = NOT_STATED
    place: _Text = NOT_STATED
    values: _Values = None


AllowedFacts = Mapping[str, NeededFact | None]


def good_facts(texts: Mapping[str, Any], values: Any, allowed: AllowedFacts) -> Facts:
    """Keep only the texts and the values that are permitted."""
    values = values if isinstance(values, dict) else {}
    return Facts(
        **{name: texts[name] for name in TEXT_FIELDS if is_fact_text(texts[name])},
        values={
            name: value
            for name, value in values.items()
            if name in allowed and fits(value, allowed[name])
        },
    )


def extract_facts(query: str, language: str, llm: LlmClient | None, allowed: AllowedFacts) -> Facts:
    """Give the facts that the query states. With no answer of an LLM, no fact is stated."""
    check_query(query)
    if llm is None:
        return Facts()
    facts = [
        (fact or NeededFact(name=name)).model_dump(include={"name", "kind", "choices"})
        for name, fact in sorted(allowed.items())
    ]
    data = {"query": query, "language": language, "facts": facts}
    try:
        reply = llm.complete_json(load_prompt("situation"), data, _LlmFacts)
    except LlmError:
        return Facts()
    return good_facts(dict(reply), reply.values, allowed)


def known_facts(session: Session, user_id: uuid.UUID | None) -> dict[str, NeededFact | None]:
    """Give the facts that the rules of an answer to this user use."""
    rules = eligible_rules(session, user_id).values()
    return merge_facts(rule_facts(rule.data) for rule in rules)


_QUESTIONS = {"en": "Give this fact: {}.", "hi": "यह जानकारी दें: {}।"}


def fact_question(name: str, fact: NeededFact | None, language: Language) -> FactQuestion:
    """Make the question for a fact. The question of the rule has priority."""
    own = None
    if fact is not None:
        own = fact.question_hi if language == "hi" else fact.question_en
    return FactQuestion(
        name=name,
        question=own or _QUESTIONS[language].format(name.replace("_", " ")),
        kind=fact.kind if fact else "text",
        choices=fact.choices if fact else [],
    )


def missing_facts(
    candidates: Sequence[Candidate], facts: Facts, language: Language = "en"
) -> list[FactQuestion]:
    """Give one question for each fact that is not known. The most necessary fact comes first.

    A value with a wrong kind or choice is not known.
    """
    needed = [rule_facts({"needed_facts": candidate.needed_facts}) for candidate in candidates]
    merged = merge_facts(needed)
    count = Counter(
        name
        for name, fact in merged.items()
        for rule in needed
        if name in rule and not fits(facts.values.get(name), fact)
    )
    # The sort is stable: for an equal count, the fact of the better candidate stays first.
    return [fact_question(name, merged[name], language) for name, _ in count.most_common()]


def create_situation(
    session: Session, *, user_id: uuid.UUID, query: str, language: str, facts: Facts
) -> Situation:
    """Keep a situation of a user. The facts are not confirmed."""
    check_query(query)
    if language not in LANGUAGES:
        raise AppError(422, "invalid_language", "The language must be en or hi.")
    good = good_facts(dict(facts), facts.values, known_facts(session, user_id))
    row = Situation(user_id=user_id, query=query, language=language, facts=good.model_dump())
    session.add(row)
    session.flush()
    return row


def get_situation(session: Session, situation_id: uuid.UUID, *, user_id: uuid.UUID) -> Situation:
    """Give a situation of this user. A situation of another user does not exist."""
    row = session.get(Situation, situation_id)
    if row is None or row.user_id != user_id:
        raise AppError(404, "not_found", "The situation does not exist.")
    return row
