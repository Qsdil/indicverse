import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import User
from app.modules.intake.models import Page
from app.modules.ocr.service import latest_runs
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.review.models import ReviewItem
from app.modules.review.service import open_item
from app.modules.texts.models import TextOrigin, TextVersion


def _true_origin(session: Session, page: Page, text: str, origin: TextOrigin) -> TextOrigin:
    """Give "edited" if the text is not equal to the source that the client names."""
    if origin == "etext":
        source = page.text_layer
    elif origin == "edited":
        return origin
    else:
        run = latest_runs(session, page.id).get(origin.removeprefix("ocr_"))
        source = run.text if run else None
    return origin if text == source else "edited"


def _close_draft(session: Session, draft: TextVersion) -> str | None:
    """Replace an open draft and its review item. Return the risk of the review item.

    Return None if a decision closed the draft before this call.
    """
    item = session.execute(
        select(ReviewItem)
        .where(
            ReviewItem.item_type == "page_text",
            ReviewItem.item_id == draft.item_id,
            ReviewItem.version == draft.version,
        )
        # A decision holds the same lock. After the wait, read the result of the decision.
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if item.status != "open":
        return None
    item.status = "replaced"
    draft.status = "replaced"
    return item.risk


def save_page_text(
    session: Session,
    page_id: uuid.UUID,
    *,
    text: str,
    origin: TextOrigin,
    base_version: int | None,
    actor: User,
    reason: str | None,
) -> TextVersion:
    """Add a new draft version of the text of a page, and open its review.

    base_version is the version that the actor changed. It is None only for the first version.
    """
    # With the lock, the second of two saves at the same time finds the version of the first.
    page = session.execute(
        select(Page).where(Page.id == page_id).with_for_update(key_share=True)
    ).scalar_one_or_none()
    if page is None:
        raise AppError(404, "not_found", "The page does not exist.")
    latest = session.execute(
        select(TextVersion)
        .where(TextVersion.page_id == page_id)
        .order_by(TextVersion.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if base_version != (latest and latest.version):
        raise AppError(409, "stale_version", "A newer version of the text of this page exists.")
    risk = _close_draft(session, latest) if latest and latest.status == "draft" else None
    row = TextVersion(
        item_id=latest.item_id if latest else uuid.uuid4(),
        page_id=page_id,
        text=text,
        origin=_true_origin(session, page, text, origin),
        version=latest.version + 1 if latest else 1,
        created_by=actor.id,
        reason=reason,
    )
    session.add(row)
    session.flush()
    area = session.execute(
        select(Source.area)
        .join(Edition, Edition.source_id == Source.id)
        .join(SourceFile, SourceFile.edition_id == Edition.id)
        .where(SourceFile.id == page.file_id)
    ).scalar_one()
    open_item(
        session,
        item_type="page_text",
        item_id=row.item_id,
        version=row.version,
        area=area,
        author_id=actor.id,
        # A new version must not remove the request for an expert.
        risk=risk or "normal",
    )
    held = {role for role, _ in user_roles(session, actor)}
    order = ("superadmin", "expert", "reviewer", "developer")
    record(
        session,
        actor_id=actor.id,
        actor_role=next((role for role in order if role in held), None),
        action="texts.page_save",
        target_type="page",
        target_id=str(page_id),
        reason=reason,
        after={
            "item_id": str(row.item_id),
            "version": row.version,
            "from_version": base_version,
            "origin": row.origin,
            "text": text,
        },
    )
    return row


def approved_text(session: Session, page_id: uuid.UUID) -> TextVersion | None:
    """Give the latest approved version. A newer draft or a rejected version does not change it."""
    return session.execute(
        select(TextVersion)
        .where(TextVersion.page_id == page_id, TextVersion.status == "approved")
        .order_by(TextVersion.version.desc())
        .limit(1)
    ).scalar_one_or_none()


def list_page_versions(session: Session, page_id: uuid.UUID) -> list[TextVersion]:
    if session.get(Page, page_id) is None:
        raise AppError(404, "not_found", "The page does not exist.")
    query = select(TextVersion).where(TextVersion.page_id == page_id)
    return list(session.execute(query.order_by(TextVersion.version)).scalars())
