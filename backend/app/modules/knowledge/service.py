"""Versioned knowledge items. A shared item follows the review and release of the texts."""

import uuid
from collections.abc import Iterable, Iterator
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Select, Sequence, and_, delete, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import breaks_constraint
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import AREAS, ROLES, User
from app.modules.engine.computable import get_computable
from app.modules.engine.conditions import FactKind, used_kinds, validate_expr
from app.modules.knowledge.models import ACTIVE_STATUSES, NODE_TYPES, Library, Node, RuleUpdate
from app.modules.knowledge.types import (
    DATA_MODELS,
    NOT_STATED,
    Line,
    RuleData,
    RuleType,
    is_storable,
    item_lines,
    rule_exprs,
    rule_facts,
)
from app.modules.releases.models import Release
from app.modules.releases.service import public_passages
from app.modules.review.models import ReviewItem
from app.modules.review.service import open_item, study_items
from app.modules.texts.models import GONE_STATUSES, Passage

LIST_LIMIT = 200
CODE_SEQUENCE = Sequence("node_code_seq")
CODE_PREFIXES = {
    "source": "SRC",
    "passage": "PSG",
    "word": "WORD",
    "sense": "SENSE",
    "entity": "ENT",
    "claim": "CLAIM",
    "rule": "RULE",
    "principle": "PRIN",
    "problem": "PROB",
    "idea": "IDEA",
    "question": "QUES",
    "shelf": "SHELF",
}
# Ruling K19: these types have no health, money, or ritual advice. Their risk is normal.
NORMAL_RISK_TYPES = {"source", "passage", "word", "sense", "entity", "question", "shelf"}
# For the other types, the names of the other areas do not show clearly that they have no such
# item. So only mathematics has a normal risk. A rule always has a high risk.
LOW_RISK_AREAS = {"mathematics"}


def risk_of(node_type: str, area: str) -> str:
    if node_type in NORMAL_RISK_TYPES or (node_type != "rule" and area in LOW_RISK_AREAS):
        return "normal"
    return "high"


def role_of(session: Session, user: User) -> str | None:
    held = {role for role, _ in user_roles(session, user)}
    return next((role for role in reversed(ROLES) if role in held), None)


def check_role(session: Session, user: User, *roles: str) -> str:
    """Give the highest role of the user. Raise AppError if the user has none of these roles."""
    if not {role for role, _ in user_roles(session, user)} & set(roles):
        raise AppError(403, "forbidden", "You do not have the necessary role.")
    return role_of(session, user) or ""


def _strings(value: Any) -> Iterator[str]:
    """Give each key and each text of the data. Use no recursion, for data of any depth."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            pending += [*item, *item.values()]
        elif isinstance(item, list):
            pending += item


def _wrong(message: str, *loc: str | int, code: str = "invalid_data") -> AppError:
    """Give the error of a step. The page finds the step with `loc`."""
    return AppError(422, code, message, {"detail": [{"loc": list(loc), "msg": message}]})


def _check_procedure(rule: RuleData) -> None:
    """Examine the steps. Raise AppError with the id of the step."""
    if rule.rule_type != "PROCEDURE":
        for name in ("steps", "materials", "purpose"):
            if getattr(rule, name) not in ([], Line()):
                raise _wrong(f"Only a PROCEDURE has the field {name}.", name)
        return
    if not rule.steps:
        raise _wrong("A PROCEDURE needs one or more steps.", "steps")
    ids = [step.id for step in rule.steps]
    for number, step in enumerate(rule.steps):
        place = ("steps", number)
        if step.id in ids[:number]:
            raise _wrong(f"Two steps have the id '{step.id}'.", *place, "id")
        if step.action.text == NOT_STATED:
            raise _wrong(f"The step '{step.id}' needs an action.", *place, "action")
        if step.computable_id is not None and not get_computable(step.computable_id):
            message = f"The step '{step.id}' needs a known computable_id."
            raise _wrong(message, *place, "computable_id", code="unknown_computable")
        for index, branch in enumerate(step.next):
            if branch.go_to not in ids:
                message = f"The step '{step.id}' goes to '{branch.go_to}', but no step has this id."
                raise _wrong(message, *place, "next", index, "go_to")
            try:
                validate_expr(branch.condition_expr)
            except AppError as error:
                message = f"In the step '{step.id}': {error.message}"
                where = (*place, "next", index, "condition_expr")
                raise _wrong(message, *where, code=error.code) from None


def checked_data(session: Session, node_type: str, data: dict[str, Any]) -> dict[str, Any]:
    """Return the data with all the default values. Raise AppError if the data is not valid."""
    # Examine the input first. An error detail with such a character also gives a server error.
    if not all(map(is_storable, _strings(data))):
        raise AppError(422, "invalid_data", "The data is not valid.")
    try:
        model = DATA_MODELS[node_type].model_validate(data)
    except ValidationError as error:
        detail = [
            {"loc": item["loc"], "msg": item["msg"]}
            for item in error.errors(include_url=False, include_input=False)
        ]
        raise AppError(422, "invalid_data", "The data is not valid.", {"detail": detail}) from None
    for name in ("condition_expr", "exception_expr"):
        expr = getattr(model, name, None)
        if expr is not None:
            validate_expr(expr)
    if getattr(model, "rule_type", None) == "COMPUTABLE" and not get_computable(
        getattr(model, "computable_id", None) or ""
    ):
        raise AppError(422, "unknown_computable", "A COMPUTABLE rule needs a known computable_id.")
    if isinstance(model, RuleData):
        _check_procedure(model)
    result = model.model_dump(mode="json")
    cited = (line["passage_item_id"] for line in item_lines(result).values())
    wanted = {uuid.UUID(item_id) for item_id in cited if item_id is not None}
    if wanted:
        found = session.execute(
            public_passages(session)
            .with_only_columns(Passage.item_id)
            .where(Passage.item_id.in_(wanted))
        ).scalars()
        if wanted - set(found):
            raise AppError(
                422, "passage_not_released", "A line refers to a passage that is not released."
            )
    # A passage of an evidence group can have no release. Then its group is not complete.
    grouped = {uuid.UUID(i) for group in result.get("evidence_groups", []) for i in group}
    if grouped:
        known = session.execute(
            select(Passage.item_id).where(
                Passage.item_id.in_(grouped), Passage.status.not_in(GONE_STATUSES)
            )
        )
        if grouped - set(known.scalars()):
            raise AppError(422, "unknown_passage", "An evidence group has an unknown passage.")
    return result


def _check_fact_kinds(session: Session, row: Node) -> None:
    """Refuse a rule that gives a fact a different kind than its conditions or another rule."""
    if row.type != "rule":
        return
    facts = {name: fact for name, fact in rule_facts(row.data).items() if fact is not None}
    if not facts:
        return

    def compare(kinds: Iterable[tuple[str, FactKind]], place: str) -> None:
        for name, kind in kinds:
            if name in facts and facts[name].kind != kind:
                raise AppError(
                    422,
                    "fact_kind_conflict",
                    f"The fact '{name}' has the kind {facts[name].kind} here and the kind {kind}"
                    f" in {place}. Use one kind or a different name.",
                )

    for expr in rule_exprs(row.data):
        compare(used_kinds(expr), "a condition of this rule")
    others = select(Node.code, Node.data).where(Node.type == "rule", Node.item_id != row.item_id)
    if row.library == "personal":
        # A personal rule does not show the drafts of the shared library.
        others = others.where(
            or_(
                and_(Node.library == "shared", Node.status.in_(ACTIVE_STATUSES)),
                Node.owner_id == row.owner_id,
            )
        )
    else:
        others = others.where(Node.library == "shared")
    others = others.where(Node.status.not_in(("rejected", "replaced", "suspended", "purged")))
    for code, data in session.execute(others.order_by(Node.code)):
        compare([(n, f.kind) for n, f in rule_facts(data).items() if f is not None], code)


def _add(session: Session, row: Node, actor: User, action: str, risk: str) -> Node:
    """Save the new version. Open its review, and write the audit row."""
    _check_fact_kinds(session, row)
    session.add(row)
    session.flush()
    # A personal item is only for its owner. So it does not go into the review queue.
    if row.library == "shared":
        open_item(
            session,
            item_type="node",
            item_id=row.item_id,
            version=row.version,
            area=row.area,
            author_id=actor.id,
            risk=risk,
        )
    personal = row.library == "personal"
    record(
        session,
        actor_id=actor.id,
        actor_role=role_of(session, actor),
        action=action,
        target_type="node",
        target_id=str(row.item_id),
        # The audit log of a personal item shows only the action, the actor, and the item id.
        reason=None if personal else row.reason,
        after=None if personal else {"code": row.code, "version": row.version, "library": "shared"},
    )
    return row


def create_item(
    session: Session,
    *,
    type: str,
    label: str,
    data: dict[str, Any],
    area: str,
    actor: User,
    library: Library = "shared",
    reason: str | None = None,
    source: Node | None = None,
) -> Node:
    """Add version 1 of a new item. `source` is the version that the item comes from."""
    if type not in NODE_TYPES or area not in AREAS:
        raise AppError(422, "invalid_data", "The type or the area is not known.")
    checked = checked_data(session, type, data)
    number = session.execute(select(CODE_SEQUENCE.next_value())).scalar_one()
    row = Node(
        item_id=uuid.uuid4(),
        version=1,
        type=type,
        code=f"{CODE_PREFIXES[type]}-{number:04d}",
        label=label,
        data=checked,
        area=area,
        status="draft",
        library=library,
        owner_id=actor.id if library == "personal" else None,
        created_by=actor.id,
        reason=reason,
        source_item_id=source.item_id if source else None,
    )
    risk = "high" if source and has_high_risk(session, source) else risk_of(type, area)
    return _add(session, row, actor, "knowledge.create", risk)


def has_high_risk(session: Session, row: Node) -> bool:
    """Tell if the review of a version has a high risk, also because a person asked an expert."""
    query = select(ReviewItem.id).where(
        ReviewItem.item_type == "node",
        ReviewItem.item_id == row.item_id,
        ReviewItem.version == row.version,
        ReviewItem.risk == "high",
    )
    return session.execute(query).first() is not None


def _visible(actor: User) -> Any:
    return or_(Node.library == "shared", Node.owner_id == actor.id)


def _stale_version() -> AppError:
    return AppError(409, "stale_version", "A newer version of this item exists.")


def new_version(
    session: Session,
    item_id: uuid.UUID,
    base_version: int,
    data: dict[str, Any],
    actor: User,
    reason: str | None,
) -> Node:
    """Add a new draft version. base_version is the version that the actor changed.

    The old version stays as it is. But an open draft of a shared item gets the status replaced,
    so that the review queue has only one version of the item.
    """
    latest = session.execute(
        select(Node)
        .where(Node.item_id == item_id, _visible(actor))
        .order_by(Node.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest is None:
        raise AppError(404, "not_found", "The item does not exist.")
    if base_version != latest.version:
        raise _stale_version()
    checked = checked_data(session, latest.type, data)
    risk = risk_of(latest.type, latest.area)
    replaced = None
    review = session.execute(
        select(ReviewItem)
        .where(
            ReviewItem.item_type == "node",
            ReviewItem.item_id == item_id,
            ReviewItem.version == latest.version,
        )
        # A decision holds the same lock. After the wait, read the result of the decision.
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    # A release locks the version. After the wait, read its result.
    session.refresh(latest, with_for_update=True)
    is_waiting = latest.status == "approved" and bool(study_items(session, [item_id]))
    if review is not None and (review.status != "approved" or latest.status == "approved"):
        # A new version must not remove the request for an expert.
        risk = "high" if review.risk == "high" else risk
        # The approval of a study proposal counts only for its newest version (Ruling K102).
        if review.status == "open" or is_waiting:
            review.status = latest.status = "replaced"
            replaced = review
    row = Node(
        item_id=item_id,
        version=latest.version + 1,
        type=latest.type,
        code=latest.code,
        label=latest.label,
        data=checked,
        area=latest.area,
        status="draft",
        library=latest.library,
        owner_id=latest.owner_id,
        created_by=actor.id,
        reason=reason,
    )
    try:
        with session.begin_nested():
            _add(session, row, actor, "knowledge.new_version", risk)
    except IntegrityError as error:
        # A parallel request made the same version.
        if breaks_constraint(error, "nodes_item_id_version_key"):
            raise _stale_version() from None
        raise
    if replaced is not None:
        # The new draft has the place of the old one in each update of the rule.
        session.execute(
            update(RuleUpdate)
            .where(RuleUpdate.rule_item_id == item_id, RuleUpdate.draft_version == latest.version)
            .values(draft_version=row.version)
        )
        record(
            session,
            actor_id=actor.id,
            actor_role=role_of(session, actor),
            action="review.replace",
            target_type="review_item",
            target_id=str(replaced.id),
            after={"status": replaced.status, "new_version": row.version},
        )
    return row


def check_can_change(versions: list[Node]) -> None:
    """Refuse a change of a personal rule from the Rule Forge (Ruling K62).

    The engine uses only the version that an expert approved. So a new version would look active,
    but it would not be. Only a rule that nobody approved has only drafts.
    """
    if versions[0].library == "personal" and any(row.status != "draft" for row in versions):
        message = "This rule comes from the Rule Forge. Stop it, and make a new draft in the forge."
        raise AppError(409, "forge_rule", message)


def stop_personal_rule(session: Session, code: str, actor: User) -> list[Node]:
    """Stop a personal rule of the actor. The engine then uses no version of it (Ruling K62)."""
    rows = list(
        session.execute(
            select(Node)
            .where(Node.code == code, Node.type == "rule", Node.library == "personal")
            .where(Node.owner_id == actor.id)
            .order_by(Node.version)
            .with_for_update()
        ).scalars()
    )
    if not rows:
        raise AppError(404, "not_found", "The rule does not exist.")
    for row in rows:
        row.status = "suspended"
    # A restore of a deleted reference must not start the rule again.
    session.execute(
        delete(RuleUpdate).where(
            RuleUpdate.rule_item_id == rows[0].item_id, RuleUpdate.trigger == "reference_removed"
        )
    )
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role=role_of(session, actor),
        action="knowledge.stop",
        target_type="node",
        target_id=str(rows[0].item_id),
    )
    return rows


def public_nodes(session: Session) -> Select[Node]:
    """Select the items of a shared answer: active, shared, and in a valid release."""
    return (
        select(Node)
        .join(Release, Release.id == Node.release_id)
        .where(
            Node.status.in_(ACTIVE_STATUSES),
            Node.library == "shared",
            Release.valid.is_(True),
        )
    )


def get_released(session: Session, item_id: uuid.UUID) -> Node | None:
    """Give the active public version of an item, or None."""
    return session.execute(
        public_nodes(session).where(Node.item_id == item_id)
    ).scalar_one_or_none()


def list_items(
    session: Session,
    actor: User,
    node_type: str | None,
    offset: int,
    shared: bool,
    rule_type: RuleType | None = None,
) -> list[Node]:
    """List the newest version of each item. `shared` is False for a user who is not staff."""
    query = select(Node).where(_visible(actor) if shared else Node.owner_id == actor.id)
    if node_type:
        query = query.where(Node.type == node_type)
    query = query.ext(distinct_on(Node.item_id)).order_by(Node.item_id, Node.version.desc())
    if rule_type:
        # Only the newest version decides. An older version can have a different type.
        newest = query.with_only_columns(Node.id).subquery()
        query = select(Node).where(
            Node.id.in_(select(newest.c.id)),
            Node.type == "rule",
            Node.data["rule_type"].astext == rule_type,
        )
        query = query.order_by(Node.item_id)
    return list(session.execute(query.offset(offset).limit(LIST_LIMIT)).scalars())


def list_versions(session: Session, code: str, actor: User) -> list[Node]:
    """List the versions of an item. A personal item of another user does not exist."""
    rows = list(
        session.execute(
            select(Node).where(Node.code == code, _visible(actor)).order_by(Node.version)
        ).scalars()
    )
    if not rows:
        raise AppError(404, "not_found", "The item does not exist.")
    return rows
