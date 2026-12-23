import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import breaks_constraint
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import User
from app.modules.register.models import Edition, Source
from app.modules.releases.models import Release
from app.modules.review.models import Approval
from app.modules.review.service import last_decisions, open_item
from app.modules.search.normalize import to_key
from app.modules.texts import importer
from app.modules.texts.models import GONE_STATUSES, Passage

LIST_LIMIT = 200


def _draft_exists() -> AppError:
    return AppError(409, "draft_exists", "A newer draft of this passage exists.")


def edit_passage(
    session: Session,
    item_id: uuid.UUID,
    padas: list[str],
    actor: User,
    role: str,
    reason: str | None = None,
) -> Passage:
    """Add a new draft version of a passage. The old version stays as it is."""
    # The lock stops a delete of the passage until the end of the edit.
    versions = session.execute(
        select(Passage)
        .where(Passage.item_id == item_id)
        .order_by(Passage.version)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).scalars()
    latest = next(reversed(versions.all()), None)
    if latest is None or latest.status in GONE_STATUSES:
        raise AppError(404, "not_found", "The passage does not exist.")
    if latest.status == "draft" and latest.version > 1:
        raise _draft_exists()
    text_dev, iast = importer.make_text(padas)
    row = Passage(
        item_id=item_id,
        edition_id=latest.edition_id,
        ref=latest.ref,
        chapter=latest.chapter,
        verse=latest.verse,
        padas=padas,
        text_dev=text_dev,
        iast=iast,
        key_slp1=to_key(text_dev),
        status="draft",
        version=latest.version + 1,
        change_reason=reason,
        created_by=actor.id,
    )
    try:
        with session.begin_nested():
            session.add(row)
    except IntegrityError as error:
        # A parallel request made the same version.
        if breaks_constraint(error, "passages_item_id_version_key"):
            raise _draft_exists() from None
        raise
    area = session.execute(
        select(Source.area)
        .join(Edition, Edition.source_id == Source.id)
        .where(Edition.id == latest.edition_id)
    ).scalar_one()
    open_item(
        session,
        item_type="passage",
        item_id=item_id,
        version=row.version,
        area=area,
        author_id=actor.id,
    )
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="texts.passage_edit",
        target_type="passage",
        target_id=str(item_id),
        reason=reason,
        after={"item_id": str(item_id), "version": row.version, "from_version": latest.version},
    )
    return row


def list_passages(session: Session, edition: str | None, status: str | None) -> list[Passage]:
    query = select(Passage).order_by(Passage.created_at.desc(), Passage.id).limit(LIST_LIMIT)
    if edition:
        query = query.join(Edition, Edition.id == Passage.edition_id).where(Edition.code == edition)
    if status:
        query = query.where(Passage.status == status)
    else:
        query = query.where(Passage.status.not_in(GONE_STATUSES))
    return list(session.execute(query).scalars())


def list_versions(
    session: Session, item_id: uuid.UUID
) -> list[tuple[Passage, datetime | None, Approval | None]]:
    """List the versions of a passage, each with its release date and its last decision."""
    rows = session.execute(
        select(Passage, Release.at)
        .outerjoin(Release, Release.id == Passage.release_id)
        .where(Passage.item_id == item_id)
        .order_by(Passage.version)
    ).all()
    decisions = last_decisions(session, "passage", item_id)
    return [(row, released_at, decisions.get(row.version)) for row, released_at in rows]
