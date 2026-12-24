"""Load the sample rules as drafts. A person must approve and release each one."""

import uuid
from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.auth.models import User
from app.modules.knowledge.models import Node
from app.modules.knowledge.service import create_item
from app.modules.register.models import Edition
from app.modules.releases.service import public_passages
from app.modules.texts.models import Passage

# Do not change this text. The engine finds a sample rule in the database with it.
REASON = "Sample rule. No expert examined it. An expert must replace or approve it."


class _RuleIn(BaseModel):
    label: str
    area: str
    # The form of RuleData. But a line has `ref`, and `evidence` has references.
    data: dict[str, Any]


class _RuleFile(BaseModel):
    rules: list[_RuleIn]


def _refs(data: dict[str, Any]) -> Iterator[str]:
    for group in data.get("evidence", []):
        yield from group
    for value in data.values():
        if isinstance(value, dict) and "ref" in value:
            yield value["ref"]


def _with_ids(data: dict[str, Any], ids: dict[str, uuid.UUID]) -> dict[str, Any]:
    """Change each reference into the id of its passage."""
    found: dict[str, Any] = {}
    for name, value in data.items():
        if name == "evidence":
            found["evidence_groups"] = [[str(ids[ref]) for ref in group] for group in value]
        elif isinstance(value, dict) and "ref" in value:
            line = {key: part for key, part in value.items() if key != "ref"}
            found[name] = {**line, "passage_item_id": str(ids[value["ref"]])}
        else:
            found[name] = value
    return found


def load_rules(session: Session, data: Any, actor: User) -> list[Node]:
    """Add each rule of the file as a shared draft with an open review."""
    try:
        rules = _RuleFile.model_validate(data).rules
    except ValidationError:
        raise AppError(422, "invalid_rules", "The file of the rules is not valid.") from None
    labels = [rule.label for rule in rules]
    same = select(Node.label).where(
        Node.type == "rule",
        Node.library == "shared",
        Node.label.in_(labels),
        Node.status.not_in(("rejected", "replaced")),
    )
    there = session.execute(same.limit(1)).scalar_one_or_none()
    if there is not None:
        raise AppError(409, "rule_exists", f"The rule '{there}' exists.")
    wanted = dict.fromkeys(ref for rule in rules for ref in _refs(rule.data))
    rows = session.execute(
        public_passages(session)
        .join(Edition, Edition.id == Passage.edition_id)
        .with_only_columns(Passage.ref, Passage.item_id)
        .where(Passage.ref.in_(wanted))
        # Two editions can have one reference. The first edition gives the passage.
        .order_by(Edition.code.desc())
    )
    ids = {ref: item_id for ref, item_id in rows}
    missing = [ref for ref in wanted if ref not in ids]
    if missing:
        raise AppError(
            422, "unknown_ref", f"These references have no released passage: {', '.join(missing)}."
        )
    return [
        create_item(
            session,
            type="rule",
            label=rule.label,
            data=_with_ids(rule.data, ids),
            area=rule.area,
            actor=actor,
            reason=REASON,
        )
        for rule in rules
    ]
