"""Delete a wrong reference, restore it, or remove its content for all time.

A delete changes statuses only. The texts leave the search and the answers, and the bin keeps the
old statuses for a restore. A purge calls one function of the database (Ruling K7), which clears
the content. This module examines the roles, and it takes the locks in the order of create_release:
the lock of the library, the review items, and then the rows.
"""

import hashlib
import re
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Text as SqlText
from sqlalchemy import and_, any_, cast, func, literal, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import canonical_json, record
from app.modules.auth.models import User, UserRole
from app.modules.bin.blocks import key_hash
from app.modules.bin.lines import PageLines, divide_lines, is_speaker_line
from app.modules.bin.models import BinItem, BlockedReference, Notification
from app.modules.engine.models import StoredAnswer
from app.modules.forge.models import ForgeDraft
from app.modules.intake.models import Page
from app.modules.knowledge import updates
from app.modules.knowledge.models import ACTIVE_STATUSES, Link, Node
from app.modules.knowledge.service import check_role
from app.modules.ocr.models import OcrRun
from app.modules.questions.service import (
    forget_questions,
    remove_questions,
    restore_questions,
)
from app.modules.register.models import Edition, Source
from app.modules.releases.service import RELEASABLE, lock_library, lock_versions
from app.modules.review.models import ReviewItem
from app.modules.study.service import forget_passage
from app.modules.texts.importer import make_text
from app.modules.texts.models import (
    GONE_STATUSES,
    TEXT_MODELS,
    Commentary,
    Passage,
    PassagePage,
    PublicText,
    TextVersion,
    Translation,
    select_text,
)

LIST_LIMIT = 200
# The purge compares a line of a page also with this number of passages before and after the removed
# one. A page can have a passage that has no link to it.
NEAR_PASSAGES = 12
# A sentence of this length identifies a text.
MIN_SENTENCE = 20


@dataclass(frozen=True)
class Impact:
    """What a delete changes. A personal rule and a forge draft are private: only their number."""

    rules: list[dict[str, Any]]
    links: list[str]
    summaries: list[dict[str, Any]]
    answers: int
    personal_rules: int
    drafts: int
    # The hash of all the items that the delete changes. A new answer does not change the hash.
    token: str


@dataclass(frozen=True)
class _Plan:
    texts: list[tuple[str, PublicText]]
    nodes: list[tuple[Node, updates.Effect]]
    links: list[Link]
    impact: Impact

    def items(self) -> set[tuple[str, uuid.UUID]]:
        return (
            {(item_type, row.item_id) for item_type, row in self.texts}
            | {("node", row.item_id) for row, _ in self.nodes}
            | {("link", row.item_id) for row in self.links}
        )


# The texts about a passage. They go into the bin with it.
_NOTES: dict[str, type[Translation] | type[Commentary]] = {
    "translation": Translation,
    "commentary": Commentary,
}


# The impact


def _texts_of(session: Session, item_type: str, item_id: uuid.UUID) -> list[tuple[str, PublicText]]:
    """Give the versions of the text. A passage takes its translations and commentaries with it."""
    if item_type not in TEXT_MODELS:
        raise AppError(422, "invalid_items", "The item type is not known.")
    model = TEXT_MODELS[item_type]
    rows: list[tuple[str, PublicText]] = [
        (item_type, row)
        for row in session.execute(
            select_text(model).where(model.item_id == item_id).order_by(model.version)
        ).scalars()
    ]
    if not rows:
        raise AppError(404, "not_found", "The item does not exist.")
    if rows[0][1].status in GONE_STATUSES:
        raise AppError(409, "already_deleted", "The item is deleted.")
    if item_type == "passage":
        for name, note in _NOTES.items():
            query = select_text(note).where(
                note.passage_item_id == item_id, note.status.not_in(GONE_STATUSES)
            )
            found = session.execute(query.order_by(note.item_id, note.version)).scalars()
            rows += [(name, row) for row in found]
    return rows


def _passage_of(row: PublicText) -> uuid.UUID:
    return row.item_id if isinstance(row, Passage) else row.passage_item_id


def _count_answers(session: Session, item_ids: Iterable[uuid.UUID]) -> int:
    wanted = literal([f"%{item_id}%" for item_id in item_ids], ARRAY(SqlText))
    query = select(func.count()).select_from(StoredAnswer)
    return session.execute(
        query.where(cast(StoredAnswer.body, SqlText).like(any_(wanted)))
    ).scalar_one()


def _plan(session: Session, item_type: str, item_id: uuid.UUID) -> _Plan:
    texts = _texts_of(session, item_type, item_id)
    source = _passage_of(texts[0][1])
    nodes: list[tuple[Node, updates.Effect]] = []
    links: list[Link] = []
    if item_type == "passage":
        # A line of a rule names a passage, and not a translation or a commentary.
        nodes = updates.removal_effects(session, item_id)
        links = list(
            session.execute(
                select(Link)
                .where(Link.evidence_passage_id == item_id, Link.status.in_(ACTIVE_STATUSES))
                .order_by(Link.item_id)
            ).scalars()
        )
    drafts = session.execute(
        select(ForgeDraft.id)
        .where(any_(ForgeDraft.passage_item_ids) == source, ForgeDraft.state != "stored")
        .order_by(ForgeDraft.id)
    ).scalars()
    draft_ids = [str(draft_id) for draft_id in drafts]
    shared = [(row, effect) for row, effect in nodes if row.library == "shared"]
    listed = [
        (row.type, {"code": row.code, "version": row.version, "effect": effect})
        for row, effect in shared
    ]
    notes = {(name, str(row.item_id)) for name, row in texts if row.item_id != item_id}
    state = [
        *([name, str(row.id), row.status] for name, row in texts),
        *([str(row.id), row.status, effect] for row, effect in nodes),
        *([str(row.id), row.status] for row in links),
        *([draft_id] for draft_id in draft_ids),
    ]
    impact = Impact(
        rules=[entry for kind, entry in listed if kind == "rule"],
        links=[str(row.item_id) for row in links],
        summaries=[{"type": kind, **entry} for kind, entry in listed if kind != "rule"]
        + [{"type": name, "item_id": note, "effect": "deleted"} for name, note in sorted(notes)],
        answers=_count_answers(session, {source, *(row.item_id for row, _ in nodes)}),
        personal_rules=len(nodes) - len(shared),
        drafts=len(draft_ids),
        token=hashlib.sha256(canonical_json(sorted(state)).encode("utf-8")).hexdigest(),
    )
    return _Plan(texts, nodes, links, impact)


def impact(session: Session, item_type: str, item_id: uuid.UUID) -> Impact:
    """Tell what a delete of this text changes. The delete needs the token."""
    return _plan(session, item_type, item_id).impact


def _lock_items(session: Session, items: Collection[tuple[str, uuid.UUID]]) -> None:
    """Lock the review items and then all the versions. Read each object again after this."""
    session.flush()
    session.execute(
        select(ReviewItem.id)
        .where(tuple_(ReviewItem.item_type, ReviewItem.item_id).in_(items))
        .order_by(ReviewItem.item_id, ReviewItem.version)
        .with_for_update()
    )
    for item_type, item_id in sorted(items, key=lambda item: (item[0], str(item[1]))):
        lock_versions(session, item_type, item_id)
    session.expire_all()


# The content


def _keys(texts: Iterable[PublicText]) -> list[str]:
    """Give each form of the texts that another table can hold: the full text and its parts.

    A speaker line is not a part, because many verses have the same line.
    """
    keys: set[str] = set()
    parts: set[str] = set()
    for row in texts:
        if isinstance(row, Passage):
            keys |= {row.text_dev, row.iast, row.key_slp1}
            parts |= {*row.padas, *(make_text([pada])[1] for pada in row.padas)}
        else:
            keys |= {row.text, row.key_norm}
            pieces = re.split(r"[\n.!?।॥]+", row.text)
            parts |= {piece for piece in pieces if len(piece.strip()) >= MIN_SENTENCE}
    keys |= {part for part in parts if not is_speaker_line(part)}
    return sorted(key for key in keys if key.strip())


def _holds(session: Session, value: str, keys: Sequence[str]) -> bool:
    """Tell if a text has the content. The purge uses the same function of the database."""
    found: bool = session.execute(
        text(
            "SELECT purge_match(:value, ARRAY(SELECT purge_key(key) FROM"
            " unnest(CAST(:keys AS text[])) AS key))"
        ),
        {"value": value, "keys": list(keys)},
    ).scalar_one()
    return found


def _near_passages(session: Session, passage_item_id: uuid.UUID) -> set[uuid.UUID]:
    """Give the passages before and after a passage in its edition."""
    edition = select(Passage.edition_id).where(Passage.item_id == passage_item_id).limit(1)
    rows = session.execute(
        select(Passage.item_id, Passage.chapter, Passage.verse, Passage.ref).where(
            Passage.edition_id == edition.scalar_subquery()
        )
    ).all()

    def place(row: Any) -> list[tuple[int, str]]:
        """Compare the numbers as numbers: "BG 2.9" comes before "BG 2.10"."""
        parts = re.findall(r"[0-9]+|[^0-9]+", row.ref)
        numbers = [(n, "") for n in (row.chapter, row.verse) if n is not None]
        return numbers + [(int(p), "") if p.isdecimal() else (-1, p) for p in parts]

    order = list(dict.fromkeys(row.item_id for row in sorted(rows, key=place)))
    own = order.index(passage_item_id)
    return set(order[max(0, own - NEAR_PASSAGES) : own + NEAR_PASSAGES + 1])


def _page_lines(
    session: Session, passage_item_id: uuid.UUID, removed: Sequence[PublicText]
) -> PageLines:
    """Find the lines of the pages of the passage that belong to the removed texts."""
    pages = select(PassagePage.page_id).where(PassagePage.passage_item_id == passage_item_id)
    lines: set[str] = set()
    for value in [
        *session.execute(select(Page.text_layer).where(Page.id.in_(pages))).scalars(),
        *session.execute(select(OcrRun.text).where(OcrRun.page_id.in_(pages))).scalars(),
        *session.execute(select(TextVersion.text).where(TextVersion.page_id.in_(pages))).scalars(),
    ]:
        # The database function divides the text in the same way.
        lines.update(re.split(r"\r\n|\r|\n", value or ""))
    for run in session.execute(select(OcrRun.lines).where(OcrRun.page_id.in_(pages))).scalars():
        lines.update(line["text"] for line in run)
    if not lines:
        return PageLines([], [])

    linked = select(PassagePage.passage_item_id).where(PassagePage.page_id.in_(pages))
    near = _near_passages(session, passage_item_id) | set(session.execute(linked).scalars())
    gone = {row.id for row in removed}
    others = [
        *session.execute(select_text(Passage).where(Passage.item_id.in_(near))).scalars(),
        *(
            row
            for note in _NOTES.values()
            for row in session.execute(
                select_text(note).where(note.passage_item_id.in_(near))
            ).scalars()
        ),
    ]
    return divide_lines(
        lines,
        removed=_printed(removed),
        parts=_keys(removed),
        others=_printed(row for row in others if row.id not in gone),
    )


def _printed(texts: Iterable[PublicText]) -> list[str]:
    """Give the forms of the texts that a page can have."""
    return [
        form
        for row in texts
        for form in ((row.text_dev, row.iast) if isinstance(row, Passage) else (row.text,))
    ]


def _remaining(session: Session, keys: Sequence[str]) -> list[str]:
    """Give the columns that still have the content, for the person who did the purge.

    A purge does not change the audit log, a signed note, a locked test case, or the same verse of
    a different edition. The catalog gives the columns, so the search also covers a new table.
    """
    columns = session.execute(
        text(
            "SELECT table_schema, table_name, column_name FROM information_schema.columns"
            " JOIN information_schema.tables USING (table_schema, table_name)"
            " WHERE table_schema IN ('public', 'personal') AND table_type = 'BASE TABLE'"
            " AND (data_type IN ('text', 'character varying', 'json', 'jsonb')"
            " OR udt_name IN ('_text', '_varchar')) ORDER BY 1, 2, 3"
        )
    ).all()
    long = [key for key in keys if len(key) >= MIN_SENTENCE]
    found = []
    for schema, table, column in columns:
        query = text(
            f'SELECT EXISTS (SELECT 1 FROM "{schema}"."{table}" WHERE purge_match("{column}"::text,'
            " ARRAY(SELECT purge_key(key) FROM unnest(CAST(:keys AS text[])) AS key)))"
        )
        if session.execute(query, {"keys": long}).scalar_one():
            found.append(f"{schema}.{table}.{column}")
    return found


# The delete


def _notify(session: Session, row: BinItem, impact: Impact) -> None:
    """Tell each SuperAdmin and each expert of the area about a delete of a developer."""
    readers = session.execute(
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .where(
            User.is_active.is_(True),
            or_(
                UserRole.role == "superadmin",
                and_(UserRole.role == "expert", UserRole.area == row.area),
            ),
        )
        .distinct()
    ).scalars()
    data = {
        "bin_id": str(row.id),
        "item_type": row.item_type,
        "item_id": str(row.item_id),
        "ref": row.ref,
        "rules": len(impact.rules),
    }
    session.add_all(
        Notification(user_id=user_id, kind="reference_deleted", data=data) for user_id in readers
    )


def delete_item(
    session: Session,
    item_type: str,
    item_id: uuid.UUID,
    reason: str,
    impact_token: str,
    actor: User,
) -> BinItem:
    """Move a text into the bin, in one transaction. `impact_token` shows what the actor read."""
    role = check_role(session, actor, "developer", "superadmin")
    lock_library(session)
    items = _plan(session, item_type, item_id).items()
    _lock_items(session, items)
    # Other requests possibly changed the items before the locks.
    plan = _plan(session, item_type, item_id)
    if plan.impact.token != impact_token or not plan.items() <= items:
        message = "The effect of this delete changed. Read it again."
        raise AppError(409, "impact_changed", message)
    if _holds(session, reason, _keys(row for _, row in plan.texts)):
        # The audit log keeps the reason also after a purge.
        raise AppError(422, "reason_has_content", "Do not write the text in the reason.")

    passage = session.execute(
        select(Passage.ref, Edition.source_id, Source.area)
        .join(Edition, Edition.id == Passage.edition_id)
        .join(Source, Source.id == Edition.source_id)
        .where(Passage.item_id == _passage_of(plan.texts[0][1]))
        .order_by(Passage.version)
        .limit(1)
    ).one()
    restore: dict[str, dict[str, str]] = {}
    for name, item in [*plan.texts, *(("link", link) for link in plan.links)]:
        restore.setdefault(name, {})[str(item.id)] = item.status
        item.status = "suspended" if name == "link" else "deleted"
    text_items = {(name, item.item_id) for name, item in plan.texts}
    reviews = session.execute(
        select(ReviewItem).where(
            tuple_(ReviewItem.item_type, ReviewItem.item_id).in_(text_items),
            ReviewItem.status == "open",
        )
    ).scalars()
    for review in reviews:
        restore.setdefault("review", {})[str(review.id)] = review.status
        review.status = "replaced"
    restore["questions"], restore["question_reviews"] = remove_questions(
        session, [node.item_id for node, _ in plan.nodes]
    )
    row = BinItem(
        id=uuid.uuid4(),
        item_type=item_type,
        item_id=item_id,
        ref=passage.ref,
        area=passage.area,
        reason=reason,
        impact={
            "rules": plan.impact.rules,
            "links": plan.impact.links,
            "summaries": plan.impact.summaries,
            "answers": plan.impact.answers,
            "personal_rules": plan.impact.personal_rules,
            "drafts": plan.impact.drafts,
        },
        restore=restore,
        deleted_by=actor.id,
    )
    session.add(row)
    session.flush()
    own = [item for name, item in plan.texts if name == item_type]
    session.add(
        BlockedReference(
            bin_id=row.id,
            source_id=passage.source_id,
            item_type=item_type,
            ref=passage.ref,
            text_hashes=sorted(
                {key_hash(t.key_slp1 if isinstance(t, Passage) else t.key_norm) for t in own}
            ),
        )
    )
    if item_type == "passage":
        updates.remove_reference(session, item_id, row.id)
    if role != "superadmin":
        _notify(session, row, plan.impact)
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="bin.delete",
        target_type=item_type,
        target_id=str(item_id),
        reason=reason,
        after={"bin_id": str(row.id), "impact": row.impact},
    )
    return row


# The restore


def _lock_bin(session: Session, bin_id: uuid.UUID) -> BinItem:
    query = select(BinItem).where(BinItem.id == bin_id).with_for_update()
    query = query.execution_options(populate_existing=True)
    return _open_row(session.execute(query).scalar_one_or_none())


def _open_row(row: BinItem | None) -> BinItem:
    if row is None:
        raise AppError(404, "not_found", "The bin does not have this item.")
    if row.restored_at is not None or row.purged_at is not None:
        raise AppError(409, "not_in_bin", "The item is restored or purged.")
    return row


def _block_of(session: Session, row: BinItem) -> BlockedReference:
    return session.execute(
        select(BlockedReference).where(BlockedReference.bin_id == row.id)
    ).scalar_one()


def _has_active_version(session: Session, link_item_id: uuid.UUID) -> bool:
    query = select(Link.id).where(Link.item_id == link_item_id, Link.status.in_(ACTIVE_STATUSES))
    return session.execute(query.limit(1)).first() is not None


def restore(session: Session, bin_id: uuid.UUID, reason: str, actor: User) -> BinItem:
    """Give each text its old status. Examine the dependent rules again."""
    role = check_role(session, actor, "developer", "superadmin")
    lock_library(session)
    row = _lock_bin(session, bin_id)
    models: dict[str, Any] = {name: RELEASABLE[name].model for name in (*TEXT_MODELS, "link")}
    changed = {
        name: [uuid.UUID(key) for key in row.restore.get(name, {})] for name in (*models, "review")
    }
    items = {
        (name, item_id)
        for name, model in models.items()
        for item_id in session.execute(
            select(model.item_id).where(model.id.in_(changed[name]))
        ).scalars()
    }
    if row.item_type == "passage":
        rules = updates.removed_items(session, row.item_id, row.id)
        items |= {("node", item_id) for item_id in rules}
    _lock_items(session, items)
    session.refresh(row)
    if row.item_type == "passage":
        edition = select(Passage.edition_id).where(Passage.item_id == row.item_id).limit(1)
        other = select(Passage.id).where(
            Passage.edition_id == edition.scalar_subquery(),
            Passage.ref == row.ref,
            Passage.status.not_in(("replaced", *GONE_STATUSES)),
        )
        if session.execute(other.limit(1)).first() is not None:
            raise AppError(409, "ref_exists", "A passage with this ref exists.", {"ref": row.ref})
    for name, model in [*models.items(), ("review", ReviewItem)]:
        for item in session.execute(select(model).where(model.id.in_(changed[name]))).scalars():
            status = row.restore[name][str(item.id)]
            if name == "link" and _has_active_version(session, item.item_id):
                # A person released a newer version with other evidence (Ruling K68).
                status = "replaced"
            item.status = status
    session.flush()
    restore_questions(
        session, row.restore.get("questions", {}), row.restore.get("question_reviews", {})
    )
    session.delete(_block_of(session, row))
    row.restored_by, row.restored_at, row.restore_reason = actor.id, datetime.now(UTC), reason
    session.flush()
    if row.item_type == "passage":
        updates.restore_reference(session, row.item_id, row.id)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="bin.restore",
        target_type=row.item_type,
        target_id=str(row.item_id),
        reason=reason,
        after={"bin_id": str(row.id)},
    )
    return row


def allow_import(session: Session, bin_id: uuid.UUID, reason: str, actor: User) -> BinItem:
    """Permit a corrected text of a deleted reference. The deleted text stays blocked."""
    role = check_role(session, actor, "developer", "superadmin")
    # A restore at the same time removes the block.
    lock_library(session)
    row = session.get(BinItem, bin_id, populate_existing=True)
    if row is None or row.item_type != "passage" or row.restored_at is not None:
        raise AppError(404, "not_found", "The bin does not have this passage.")
    block = _block_of(session, row)
    block.allowed_by, block.allowed_at = actor.id, datetime.now(UTC)
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="bin.allow_import",
        target_type=row.item_type,
        target_id=str(row.item_id),
        reason=reason,
        after={"bin_id": str(row.id)},
    )
    return row


# The purge


@dataclass(frozen=True)
class Purged:
    row: BinItem
    # The codes of the active shared items that had the content. They left the answers.
    lost: list[str]
    # The columns that still have the content.
    remaining: list[str]
    # The number of the different lines that went away from the pages.
    removed_lines: int
    # The lines of the pages that are similar to the content, but stay. A person must read them.
    unclear: list[str]


@dataclass(frozen=True)
class PurgeLines:
    """What a purge does to the lines of the pages. The purge needs the token."""

    removed: list[str]
    unclear: list[str]
    token: str


def _purged_texts(session: Session, row: BinItem) -> list[PublicText]:
    """Give each version of the text. A passage takes its translations and commentaries."""
    model = TEXT_MODELS[row.item_type]
    rows: list[PublicText] = list(
        session.execute(select_text(model).where(model.item_id == row.item_id)).scalars()
    )
    if row.item_type == "passage":
        for note in _NOTES.values():
            query = select_text(note).where(note.passage_item_id == row.item_id)
            rows += session.execute(query).scalars()
    return rows


def _show_lines(lines: PageLines) -> PurgeLines:
    lists = canonical_json([sorted(lines.removed), sorted(lines.unclear)])
    token = hashlib.sha256(lists.encode("utf-8")).hexdigest()
    return PurgeLines(lines.removed, lines.unclear, token)


def _lock_pages(session: Session, passage_item_id: uuid.UUID) -> None:
    """Lock the pages of a passage and their texts. A new text of a page then waits."""
    pages = select(PassagePage.page_id).where(PassagePage.passage_item_id == passage_item_id)
    for model, key in (
        (Page, Page.id),
        (OcrRun, OcrRun.page_id),
        (TextVersion, TextVersion.page_id),
    ):
        rows = select(model.id).where(key.in_(pages)).order_by(model.id)
        session.execute(rows.with_for_update())


def purge_lines(session: Session, bin_id: uuid.UUID, actor: User) -> PurgeLines:
    """Tell which lines of the pages a purge removes, and which similar lines stay."""
    check_role(session, actor, "superadmin")
    row = _open_row(session.get(BinItem, bin_id))
    rows = _purged_texts(session, row)
    return _show_lines(_page_lines(session, _passage_of(rows[0]), rows))


def purge(
    session: Session, bin_id: uuid.UUID, confirm_code: str, lines_token: str, actor: User
) -> Purged:
    """Remove the content of a deleted text from the database. Nobody can undo this.

    The rows stay with their ids and with no content. `confirm_code` is the reference of the item.
    `lines_token` shows which lines of the pages the actor read (Ruling K79).
    """
    role = check_role(session, actor, "superadmin")
    lock_library(session)
    row = _lock_bin(session, bin_id)
    if confirm_code != row.ref:
        raise AppError(422, "wrong_code", "The confirmation is not the reference of the item.")
    rows = _purged_texts(session, row)
    keys = _keys(rows)
    item_ids = {text_row.item_id for text_row in rows}
    _lock_pages(session, _passage_of(rows[0]))
    page_lines = _show_lines(_page_lines(session, _passage_of(rows[0]), rows))
    if page_lines.token != lines_token:
        raise AppError(409, "purge_changed", "The lines of the pages changed. Read them again.")
    session.flush()
    lost = session.execute(
        text("SELECT purge_reference(:type, :id, CAST(:keys AS text[]), CAST(:lines AS text[]))"),
        {
            "type": row.item_type,
            "id": row.item_id,
            "keys": keys,
            "lines": page_lines.removed,
        },
    ).scalar_one()
    # purge_reference does the approvals of the texts and of the nodes, but not of the links.
    session.execute(
        text(
            "UPDATE approvals SET note = 'reference removed' FROM review_items"
            " WHERE review_items.id = review_item_id AND review_items.item_type = 'link'"
            " AND purge_match(note, ARRAY(SELECT purge_key(key)"
            " FROM unnest(CAST(:keys AS text[])) AS key)) AND review_items.item_id IN ("
            "SELECT item_id FROM links WHERE evidence_passage_id = :source)"
        ),
        {"keys": keys, "source": _passage_of(rows[0])},
    )
    # A judgement of a forge draft can also quote the text.
    session.execute(
        text(
            "UPDATE personal.forge_judgements SET text = 'reference removed'"
            " WHERE purge_match(text, ARRAY(SELECT purge_key(key)"
            " FROM unnest(CAST(:keys AS text[])) AS key)) AND draft_id IN ("
            "SELECT id FROM personal.forge_drafts WHERE :source = ANY (passage_item_ids))"
        ),
        {"keys": keys, "source": _passage_of(rows[0])},
    )
    forget_passage(session, _passage_of(rows[0]), keys)
    forget_questions(session, row.item_type, _passage_of(rows[0]), keys)
    # The function changed rows that the session has in memory.
    session.expire_all()
    # A translation can have its own row in the bin from an earlier delete.
    closed = session.execute(
        select(BinItem).where(
            BinItem.item_id.in_(item_ids),
            BinItem.restored_at.is_(None),
            BinItem.purged_at.is_(None),
        )
    ).scalars()
    for each in closed:
        each.purged_by, each.purged_at = actor.id, datetime.now(UTC)
    session.flush()
    remaining = _remaining(session, keys)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="bin.purge",
        target_type=row.item_type,
        target_id=str(row.item_id),
        after={
            "bin_id": str(row.id),
            "lost": lost,
            "remaining": remaining,
            "removed_lines": len(page_lines.removed),
            "unclear": len(page_lines.unclear),
        },
    )
    return Purged(row, lost, remaining, len(page_lines.removed), page_lines.unclear)


# The lists


def list_bin(session: Session, offset: int) -> list[BinItem]:
    query = select(BinItem).order_by(BinItem.deleted_at.desc(), BinItem.id)
    return list(session.execute(query.offset(offset).limit(LIST_LIMIT)).scalars())


def list_notifications(session: Session, user: User) -> list[Notification]:
    query = select(Notification).where(Notification.user_id == user.id)
    query = query.order_by(Notification.created_at.desc(), Notification.id)
    return list(session.execute(query.limit(LIST_LIMIT)).scalars())


def read_notifications(session: Session, user: User, ids: Sequence[uuid.UUID]) -> None:
    """Mark notifications of the user as read. An id of a different user changes nothing."""
    session.execute(
        update(Notification)
        .where(
            Notification.id.in_(ids),
            Notification.user_id == user.id,
            Notification.read_at.is_(None),
        )
        .values(read_at=datetime.now(UTC))
    )
