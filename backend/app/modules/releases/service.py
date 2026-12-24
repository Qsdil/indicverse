import hashlib
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, any_, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Session, aliased

from app.errors import AppError
from app.modules.audit.service import canonical_json, record
from app.modules.auth.models import User
from app.modules.jobs import service as jobs
from app.modules.knowledge.models import ACTIVE_STATUSES, Link, Node
from app.modules.releases import signing
from app.modules.releases.models import Release
from app.modules.review.models import Approval, ReviewItem
from app.modules.review.service import REVIEWABLE, authors
from app.modules.texts.models import (
    GONE_STATUSES,
    Commentary,
    Passage,
    PassagePage,
    Translation,
)

LIST_LIMIT = 200
# The fixed key of the lock in lock_library.
LIBRARY_LOCK_KEY = 7_406_201_003
type ReleaseRow = Passage | Translation | Commentary | Node | Link
# The models and the signed content of the types that can be released.
RELEASABLE: dict[str, Any] = {
    name: kind for name, kind in REVIEWABLE.items() if kind.content is not None
}


def public_passages(session: Session) -> Select[Passage]:
    """Select the passages that the public can see: released, in a valid release."""
    return (
        select(Passage)
        .join(Release, Release.id == Passage.release_id)
        .where(Passage.status == "released", Release.valid.is_(True))
    )


def _public_notes[Row: (Translation, Commentary)](model: type[Row]) -> Select[Row]:
    """Select the public texts about a passage. Their passage item must also be public."""
    public_passage_items = (
        select(Passage.item_id)
        .join(Release, Release.id == Passage.release_id)
        .where(Passage.status == "released", Release.valid.is_(True))
    )
    return (
        select(model)
        .join(Release, Release.id == model.release_id)
        .where(
            model.status == "released",
            Release.valid.is_(True),
            model.passage_item_id.in_(public_passage_items),
        )
    )


def public_translations(session: Session) -> Select[Translation]:
    return _public_notes(Translation)


def public_commentaries(session: Session) -> Select[Commentary]:
    return _public_notes(Commentary)


def _passage_refs(
    session: Session, passage_item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Give the reference of each passage, from its first version."""
    if not passage_item_ids:
        return {}
    rows = session.execute(
        select(Passage.item_id, Passage.ref)
        # One array parameter. With IN, each id is one parameter, and Postgres accepts 65,535.
        .where(Passage.item_id == any_(literal(list(passage_item_ids), ARRAY(UUID(as_uuid=True)))))
        .order_by(Passage.version.desc())
    )
    # A later row, with a lower version, replaces an earlier row.
    return {item_id: ref for item_id, ref in rows}


def _page_links(
    session: Session, passage_item_ids: Collection[uuid.UUID]
) -> defaultdict[uuid.UUID, list[dict[str, Any]]]:
    """Give the page links of each passage item, in the form of the manifest."""
    links: defaultdict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    for item_id, page_id, position in session.execute(
        select(PassagePage.passage_item_id, PassagePage.page_id, PassagePage.position)
        # One array parameter, as in _passage_refs.
        .where(
            PassagePage.passage_item_id
            == any_(literal(list(passage_item_ids), ARRAY(UUID(as_uuid=True))))
        )
        .order_by(PassagePage.position, PassagePage.page_id)
    ):
        links[item_id].append({"page_id": str(page_id), "position": position})
    return links


def _hash_content(item_type: str, row: ReleaseRow, refs: dict[uuid.UUID, str]) -> str:
    content = RELEASABLE[item_type].content(row, refs)
    return hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()


def _refs_of(session: Session, rows: Iterable[ReleaseRow]) -> dict[uuid.UUID, str]:
    return _passage_refs(
        session,
        {row.passage_item_id for row in rows if isinstance(row, Translation | Commentary)},
    )


def content_sha256(session: Session, row: Passage) -> str:
    """Hash the public fields of a passage row (Ruling R16)."""
    return _hash_content("passage", row, _refs_of(session, [row]))


def _check_independent(session: Session, item_type: str, row: ReleaseRow, releaser: User) -> None:
    review = session.execute(
        select(ReviewItem).where(
            ReviewItem.item_type == item_type,
            ReviewItem.item_id == row.item_id,
            ReviewItem.version == row.version,
        )
    ).scalar_one_or_none()
    if review is None or review.status != "approved":
        raise AppError(409, "not_approved", "Each item must be approved before release.")
    approvers = set(
        session.execute(
            select(Approval.approver_id).where(
                Approval.review_item_id == review.id, Approval.decision == "approve"
            )
        ).scalars()
    )
    if releaser.id in {row.created_by} | authors(session, review).keys() | approvers:
        raise AppError(
            403,
            "releaser_not_independent",
            "The author or an approver of an item cannot release it.",
        )


def lock_versions(session: Session, item_type: str, item_id: uuid.UUID) -> list[ReleaseRow]:
    model = RELEASABLE[item_type].model
    return list(
        session.execute(
            select(model)
            .where(model.item_id == item_id)
            .order_by(model.version)
            .with_for_update()
            # Read the rows again after the lock. An old object can be out of date.
            .execution_options(populate_existing=True)
        ).scalars()
    )


def lock_library(session: Session) -> None:
    """Let only one release or delete run at a time. The lock ends with the transaction.

    So a release cannot use a source that a delete removes at the same time. Take this lock first,
    then the review items, and then the rows in the order of create_release.
    """
    session.execute(select(func.pg_advisory_xact_lock(LIBRARY_LOCK_KEY)))


def _check_sources(session: Session, rows: Sequence[ReleaseRow]) -> None:
    """Refuse an item that depends on a deleted passage. The lock of the library is necessary."""
    # The module engine uses this module, so this import cannot be at the start.
    from app.modules.engine.select import cited_passages

    cited = {item_id for row in rows if isinstance(row, Node) for item_id in cited_passages(row)}
    cited |= {
        row.evidence_passage_id
        for row in rows
        if isinstance(row, Link) and row.evidence_passage_id is not None
    }
    gone = select(Passage.id).where(Passage.item_id.in_(cited), Passage.status.in_(GONE_STATUSES))
    if cited and session.execute(gone.limit(1)).first() is not None:
        raise AppError(409, "reference_removed", "An item depends on a deleted passage.")


def create_release(
    session: Session,
    item_refs: Sequence[tuple[str, uuid.UUID, int]],
    releaser: User,
    note: str | None,
) -> Release:
    """Sign a manifest of approved items and make the items public.

    A new version of a passage marks the rules that depend on it.
    """
    # The module knowledge uses this module, so this import cannot be at the start.
    from app.modules.knowledge import updates

    if not item_refs:
        raise AppError(422, "invalid_items", "The release needs one or more items.")
    if any(item_type not in RELEASABLE for item_type, _, _ in item_refs):
        raise AppError(422, "invalid_items", "An item type is not known.")
    keys = [(item_type, str(item_id)) for item_type, item_id, _ in item_refs]
    if len(set(keys)) != len(keys):
        raise AppError(422, "invalid_items", "The release has the same item more than one time.")

    lock_library(session)
    here = {item_id for item_type, item_id, _ in item_refs if item_type == "node"}
    passages_here = {item_id for item_type, item_id, _ in item_refs if item_type == "passage"}
    # A rule of this release has a review and a release for the new text. So it gets no mark.
    dependents = updates.dependents(session, passages_here) - here
    updates.lock_reviews(session, dependents)
    # Lock all versions of each item in a fixed order. This prevents deadlocks.
    locked = {
        (item_type, item_id): lock_versions(session, item_type, item_id)
        for item_type, item_id in sorted(
            {ref[:2] for ref in item_refs} | {("node", item_id) for item_id in dependents},
            key=lambda ref: (ref[0], str(ref[1])),
        )
    }
    selected = []
    for item_type, item_id, version in sorted(item_refs, key=lambda ref: (ref[0], str(ref[1]))):
        versions = locked[item_type, item_id]
        row = next((v for v in versions if v.version == version), None)
        # A personal item of another user does not exist for the releaser.
        hidden = isinstance(row, Node) and row.library == "personal" and row.owner_id != releaser.id
        if row is None or hidden:
            raise AppError(404, "not_found", "An item does not exist.")
        selected.append((item_type, row, versions))

    for item_type, row, versions in selected:
        # A suspended version also had a release. An older version must not come after it.
        released = [v.version for v in versions if v.release_id is not None]
        if released and row.version <= max(released):
            raise AppError(409, "older_version", "A same or newer version of an item is released.")
    for item_type, row, _ in selected:
        if row.status != "approved":
            raise AppError(409, "not_approved", "Each item must be approved before release.")
    for item_type, row, _ in selected:
        _check_independent(session, item_type, row, releaser)

    for _, row, _ in selected:
        if not isinstance(row, Translation | Commentary) or row.passage_item_id in passages_here:
            continue
        public = session.execute(
            public_passages(session).where(Passage.item_id == row.passage_item_id).limit(1)
        ).first()
        if public is None:
            raise AppError(
                409,
                "passage_not_released",
                "The passage of a translation or a commentary is not released.",
            )

    _check_sources(session, [row for _, row, _ in selected])

    at = datetime.now(UTC)
    refs = _refs_of(session, [row for _, row, _ in selected])
    links = _page_links(session, passages_here)
    manifest = {
        "items": [
            {
                "type": item_type,
                "item_id": str(row.item_id),
                "version": row.version,
                "content_sha256": _hash_content(item_type, row, refs),
                # The signature covers the page links. A later link gives no public image.
                **({"pages": links[row.item_id]} if isinstance(row, Passage) else {}),
            }
            for item_type, row, _ in selected
        ],
        "at": at.isoformat(),
        "releaser_id": str(releaser.id),
        "note": note,
    }
    release = Release(
        manifest=manifest,
        manifest_sha256=signing.manifest_sha256(manifest),
        signature=signing.sign(manifest),
        releaser_id=releaser.id,
        note=note,
        at=at,
        valid=True,
    )
    session.add(release)
    session.flush()

    changed = [
        row.item_id
        for item_type, row, versions in selected
        if item_type == "passage" and any(v.release_id is not None for v in versions)
    ]
    # Replace the old versions first. The unique index allows one released version (R19).
    for _, row, versions in selected:
        for other in versions:
            if other.status in ACTIVE_STATUSES:
                other.status = "replaced"
    session.flush()
    for _, row, _ in selected:
        row.status = "released"
        row.release_id = release.id
    session.flush()
    for item_id in changed:
        reason = "A new version of a source passage is released."
        updates.mark_dependents_stale(session, item_id, reason, skip=here)

    # No code reads the embedding of a commentary. A long commentary could stop the job, and then
    # the passages of the release would get no embedding.
    to_embed = [
        [item_type, str(row.item_id), row.version]
        for item_type, row, _ in selected
        if item_type in ("passage", "translation", "node")
    ]
    if to_embed:
        jobs.enqueue(session, "embed_items", {"items": to_embed})
    # The module questions uses this module, so this import cannot be at the start.
    from app.modules.questions.service import enqueue_rules

    rules = [row for _, row, _ in selected if isinstance(row, Node) and row.type == "rule"]
    enqueue_rules(session, rules)
    record(
        session,
        actor_id=releaser.id,
        actor_role="superadmin",
        action="release.create",
        target_type="release",
        target_id=str(release.id),
        after={"items": len(selected), "manifest_sha256": release.manifest_sha256},
    )
    return release


# The type of each field of one item in a manifest.
_ITEM_FORM = {"type": str, "item_id": str, "version": int, "content_sha256": str}


# The type of each field of one page link of a passage.
_LINK_FORM = {"page_id": str, "position": int}


def _has_form(values: Any, form: dict[str, type]) -> bool:
    return isinstance(values, list) and all(
        isinstance(value, dict)
        and all(isinstance(value.get(name), kind) for name, kind in form.items())
        for value in values
    )


def _has_item_form(items: Any) -> bool:
    # The releases of the earlier versions have no page links in the manifest.
    return _has_form(items, _ITEM_FORM) and all(
        _has_form(item.get("pages", []), _LINK_FORM) for item in items
    )


def _manifest_problem(release: Release) -> str | None:
    """Return the cause if the signed data and the release do not agree, else None."""
    manifest = release.manifest
    if not signing.verify(manifest, release.signature):
        return "The signature does not match the manifest."
    if signing.manifest_sha256(manifest) != release.manifest_sha256:
        return "The hash does not match the manifest."
    try:
        if manifest["releaser_id"] != str(release.releaser_id):
            return "The releaser does not match the manifest."
        if datetime.fromisoformat(manifest["at"]) != release.at:
            return "The date does not match the manifest."
        if not _has_item_form(manifest["items"]):
            return "The manifest does not have the correct form."
    except (KeyError, TypeError, ValueError):
        return "The manifest does not have the correct form."
    # The releases of the earlier versions have no note in the manifest.
    if "note" in manifest and manifest["note"] != release.note:
        return "The note does not match the manifest."
    return None


def signed_passages(
    session: Session, passages: Collection[Passage]
) -> dict[uuid.UUID, set[tuple[str, int]]]:
    """Give the passages whose text agrees with a signed manifest, and their signed page links.

    Each key is the row id of a passage. Each link is a page id and a position. A release of an
    earlier version has no page links, so its passages have an empty set.
    The column `valid` has the result of the last full check, at the start of the program. This
    function examines the signatures now. It uses one query.
    """
    if not passages:
        return {}
    releases = session.execute(
        select(Release).where(
            Release.id.in_({row.release_id for row in passages}), Release.valid.is_(True)
        )
    ).scalars()
    signed = {
        (release.id, item["item_id"], item["version"], item["content_sha256"]): item.get(
            "pages", []
        )
        for release in releases
        if _manifest_problem(release) is None
        for item in release.manifest["items"]
        if item["type"] == "passage"
    }
    found = {}
    for row in passages:
        key = (row.release_id, str(row.item_id), row.version, content_sha256(session, row))
        if key in signed:
            found[row.id] = {(link["page_id"], link["position"]) for link in signed[key]}
    return found


def _release_problem(session: Session, release: Release) -> str | None:
    """Return the cause if the release is not correct, else None."""
    problem = _manifest_problem(release)
    if problem is not None:
        return problem
    manifest = release.manifest
    # Read the items with one query for each table. One query for each item is too slow.
    actual = {
        (item_type, row.item_id, row.version): row
        for item_type, kind in RELEASABLE.items()
        for row in session.execute(
            select(kind.model)
            .where(kind.model.release_id == release.id)
            # Read the rows again. An old object in the session can be out of date.
            .execution_options(populate_existing=True)
        ).scalars()
    }
    refs = _refs_of(session, actual.values())
    expected = set()
    try:
        for item in manifest["items"]:
            if item["type"] not in RELEASABLE or not isinstance(item["version"], int):
                return "The manifest does not have the correct form."
            key = (item["type"], uuid.UUID(item["item_id"]), item["version"])
            row = actual.get(key)
            # A purge removes the content of a row, and no answer shows this row.
            if row is None or (
                row.status != "purged"
                and _hash_content(item["type"], row, refs) != item["content_sha256"]
            ):
                return "A text does not match the manifest."
            expected.add(key)
    except (KeyError, TypeError, ValueError, AttributeError):
        return "The manifest does not have the correct form."
    # No other row can claim this release.
    return (
        None if actual.keys() == expected else "The release has a text that is not in the manifest."
    )


def verify_all_releases(session: Session) -> list[uuid.UUID]:
    """Check each valid release. Mark each failed release not valid. Return the failed ids."""
    releases = session.execute(
        select(Release).where(Release.valid.is_(True)).order_by(Release.at, Release.id)
    ).scalars()
    failed = []
    for release in list(releases):
        problem = _release_problem(session, release)
        if problem is None:
            continue
        release.valid = False
        failed.append(release.id)
        session.flush()
        record(
            session,
            actor_id=None,
            actor_role=None,
            action="release.invalid",
            target_type="release",
            target_id=str(release.id),
            reason=problem,
        )
    return failed


def present(release: Release, releaser_name: str) -> dict[str, Any]:
    return {
        "id": release.id,
        "at": release.at,
        "releaser_id": release.releaser_id,
        "releaser_name": releaser_name,
        "note": release.note,
        "valid": release.valid,
        "manifest_sha256": release.manifest_sha256,
        "manifest": release.manifest,
    }


def list_releases(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Release, User.display_name)
        .join(User, User.id == Release.releaser_id)
        .order_by(Release.at.desc(), Release.id)
        .limit(LIST_LIMIT)
    )
    return [present(release, name) for release, name in rows]


def _ref(row: ReleaseRow, refs: dict[uuid.UUID, str]) -> str | None:
    if isinstance(row, Node):
        return row.code
    if isinstance(row, Link):
        return None
    return row.ref if isinstance(row, Passage) else refs.get(row.passage_item_id)


def list_candidates(session: Session) -> list[dict[str, Any]]:
    """List the approved items that are not released."""
    found: list[tuple[str, ReleaseRow]] = []
    for item_type, kind in RELEASABLE.items():
        model = kind.model
        # A version that is older than a released version can stay approved. It cannot be released.
        released = aliased(model)
        newer = (
            select(released.id)
            .where(released.item_id == model.item_id, released.release_id.is_not(None))
            .where(released.version >= model.version)
            .exists()
        )
        query = select(model).where(model.status == "approved", ~newer)
        if model is Node:
            # A personal item is private, and it has no release.
            query = query.where(Node.library == "shared")
        rows = session.execute(
            query.order_by(model.created_at, model.id).limit(LIST_LIMIT)
        ).scalars()
        found += [(item_type, row) for row in rows]
    refs = _refs_of(session, [row for _, row in found])
    return [
        {
            "type": item_type,
            "item_id": row.item_id,
            "version": row.version,
            "ref": _ref(row, refs),
        }
        for item_type, row in found
    ]
