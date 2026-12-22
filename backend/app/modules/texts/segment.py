import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import Area, User
from app.modules.intake.models import Page
from app.modules.intake.parsers import ParseResult
from app.modules.intake.parsers.models import ParseIssue
from app.modules.intake.parsers.plain import ends_in_verse, parse_lines, split_lines
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.review.models import ReviewItem
from app.modules.search.letters import has_letter
from app.modules.texts.importer import MAX_PADA_LENGTH, MAX_PADAS, import_texts, over_limit
from app.modules.texts.models import PassagePage
from app.modules.texts.page_text import approved_text

# One request reads the text of these pages. A chapter usually has fewer pages.
MAX_SEGMENT_PAGES = 100


def _get_file(session: Session, file_id: uuid.UUID) -> SourceFile:
    file = session.get(SourceFile, file_id)
    if file is None:
        raise AppError(404, "not_found", "The file does not exist.")
    return file


def _page_ids(session: Session, file_id: uuid.UUID) -> dict[int, uuid.UUID]:
    rows = session.execute(select(Page.number, Page.id).where(Page.file_id == file_id))
    return {number: page_id for number, page_id in rows}


def _starts_in_verse(session: Session, page_ids: dict[int, uuid.UUID], page_from: int) -> bool:
    """Tell if the first verse of a page can start on an earlier page.

    A page with no letters does not give the answer, so read the page before it. An earlier page
    with no approved text can have the start of the verse.
    """
    for number in range(page_from - 1, 0, -1):
        version = approved_text(session, page_ids[number]) if number in page_ids else None
        if version is None:
            return True
        if has_letter(version.text):
            return ends_in_verse(version.text)
    return False


def add_limit_issues(result: ParseResult) -> ParseResult:
    """Add an issue for each passage that the import refuses because of a limit."""
    result.issues += [
        # The text of the issue is the ref, so that the screen can find the passage.
        ParseIssue(passage.line, "over_limit", passage.ref)
        for passage in result.passages
        if over_limit(passage.padas)
    ]
    return result


def segment_pages(
    session: Session, file_id: uuid.UUID, page_from: int, page_to: int
) -> ParseResult:
    """Read the verses from the approved text of the pages from page_from to page_to."""
    if page_from > page_to:
        raise AppError(422, "invalid_range", "The first page is after the last page.")
    if page_to - page_from >= MAX_SEGMENT_PAGES:
        raise AppError(
            422, "range_too_large", f"The maximum is {MAX_SEGMENT_PAGES} pages in one request."
        )
    file = _get_file(session, file_id)
    page_ids = _page_ids(session, file_id)
    lines: list[str] = []
    line_pages: list[int] = []
    for number in range(page_from, page_to + 1):
        if number not in page_ids:
            raise AppError(
                404, "page_not_found", "The file does not have this page.", {"page_number": number}
            )
        version = approved_text(session, page_ids[number])
        if version is None:
            raise AppError(
                409, "page_not_approved", "The page has no approved text.", {"page_number": number}
            )
        page_lines = split_lines(version.text)
        if not page_lines[-1]:
            # The line end at the end of a page does not make a blank line in a verse.
            page_lines.pop()
        lines.extend(page_lines)
        line_pages.extend([number] * len(page_lines))
    code = session.execute(
        select(Source.code)
        .join(Edition, Edition.source_id == Source.id)
        .where(Edition.id == file.edition_id)
    ).scalar_one()
    result = parse_lines(
        lines,
        code,
        line_pages,
        cut_start=_starts_in_verse(session, page_ids, page_from),
        cut_end=page_to < max(file.page_count or 0, *page_ids),
    )
    return add_limit_issues(result)


def _save_issue_codes(session: Session, codes: dict[uuid.UUID, list[str]]) -> None:
    """Keep the issues of each new verse on its review item. The reviewer sees them there."""
    if not codes:
        return
    items = session.execute(
        select(ReviewItem).where(ReviewItem.item_type == "passage", ReviewItem.item_id.in_(codes))
    ).scalars()
    for item in items:
        item.issue_codes = codes[item.item_id]


def import_passages(
    session: Session,
    file: SourceFile,
    result: ParseResult,
    area: Area,
    refs: list[str],
    actor: User,
    role: str,
) -> list[str]:
    """Send the selected passages of a file to the review, and add the links to their pages.

    Return the refs of the new passages. An unknown ref imports nothing.
    """
    wanted = list(dict.fromkeys(refs))
    found = {passage.ref: passage for passage in result.passages}
    for ref in wanted:
        if ref not in found:
            raise AppError(
                422, "unknown_ref", "The file has no passage with this ref.", {"ref": ref}
            )
        if over_limit(found[ref].padas):
            message = (
                f"The verse {ref} is over an import limit: {MAX_PADAS} lines, or "
                f"{MAX_PADA_LENGTH} characters in a line."
            )
            raise AppError(422, "over_limit", message, {"ref": ref})
    edition = session.get_one(Edition, file.edition_id)
    passages = [
        {"ref": ref, "chapter": found[ref].chapter, "verse": found[ref].verse}
        | {"padas": found[ref].padas}
        for ref in wanted
    ]
    data = {"edition_code": edition.code, "area": area, "passages": passages}
    item_ids = import_texts(session, data, actor, role).item_ids
    _save_issue_codes(
        session, {item_ids[ref]: found[ref].issue_codes for ref in wanted if found[ref].issue_codes}
    )
    page_ids = _page_ids(session, file.id)
    session.add_all(
        PassagePage(passage_item_id=item_ids[ref], page_id=page_ids[number], position=position)
        for ref in wanted
        for position, number in enumerate(found[ref].pages, start=1)
    )
    session.flush()
    return wanted


def import_segment(
    session: Session,
    file_id: uuid.UUID,
    page_from: int,
    page_to: int,
    area: Area,
    refs: list[str],
    actor: User,
    role: str,
) -> tuple[int, ParseResult]:
    """Import the selected passages of a range of pages. Return their number and the result."""
    result = segment_pages(session, file_id, page_from, page_to)
    file = _get_file(session, file_id)
    wanted = import_passages(session, file, result, area, refs, actor, role)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="texts.segment",
        target_type="file",
        target_id=str(file_id),
        after={
            "page_from": page_from,
            "page_to": page_to,
            "area": area,
            "refs": wanted,
            "issues": [{"line": issue.line, "code": issue.code} for issue in result.issues],
        },
    )
    return len(wanted), result
