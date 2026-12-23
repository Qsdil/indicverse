# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""A delete at the same time as a release or a second delete.

These tests use real transactions in a separate database, because an audit row stays for all time.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.auth.models import User
from app.modules.bin import service
from app.modules.intake.models import Page
from app.modules.knowledge.models import Node
from app.modules.register.models import SourceFile
from app.modules.releases.service import create_release
from app.modules.texts.models import Passage, PassagePage
from tests.conftest import make_user, publish_fixture
from tests.knowledge.test_items import AREA, FIXTURE, approve, make, rule_data
from tests.test_migrations import _alembic, empty_database

WHY = "The number of the verse is wrong."


@pytest.fixture
def library(empty_database):
    """Commit two released passages, and a rule that has one of them as sufficient evidence."""
    engine = empty_database
    _alembic(engine, "upgrade", "head")
    with Session(engine) as session:
        publish_fixture(session, FIXTURE)
        first, second = session.execute(
            select(Passage).where(Passage.status == "released").order_by(Passage.ref).limit(2)
        ).scalars()
        author = make_user(session, "developer", totp=True)
        superadmin = make_user(session, "superadmin", totp=True)
        rule = make(
            session,
            author,
            data=rule_data(evidence_groups=[[str(first.item_id)], [str(second.item_id)]]),
        )
        for role in ("reviewer", "expert"):
            approve(session, rule, make_user(session, role, area=AREA, totp=True))
        session.commit()
        return engine, first.item_id, second.item_id, rule.item_id, superadmin.id


def delete(session, item_id, token, user_id):
    return service.delete_item(session, "passage", item_id, WHY, token, session.get(User, user_id))


def publish(session, rule_id, user_id):
    create_release(session, [("node", rule_id, 1)], session.get(User, user_id), None)


def second_after_first(engine, first, second):
    """Start `second` while `first` has no commit. Commit `first` when `second` waits for a lock.

    Give the error code of `second`, or None.
    """

    def run():
        with Session(engine) as session:
            try:
                second(session)
            except AppError as error:
                return error.code
            session.commit()
            return None

    waits = text(
        "SELECT count(*) FROM pg_locks WHERE NOT granted AND pid IN (SELECT pid FROM pg_locks"
        " WHERE database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
    )
    with Session(engine) as session, ThreadPoolExecutor(1) as pool:
        first(session)
        done = pool.submit(run)
        with engine.connect() as watcher:
            while not done.done() and not watcher.execute(waits).scalar_one():
                threading.Event().wait(0.01)
        assert not done.done(), "The second transaction did not wait."
        session.commit()
        return done.result()


def status_of(engine, item_id):
    with Session(engine) as session:
        query = select(Node.status).where(Node.item_id == item_id).order_by(Node.version)
        return list(session.execute(query).scalars())


def token_of(engine, item_id):
    with Session(engine) as session:
        return service.impact(session, "passage", item_id).token


def test_a_release_after_a_delete_is_refused(library):
    engine, first, _, rule, user = library
    token = token_of(engine, first)
    code = second_after_first(
        engine,
        lambda session: delete(session, first, token, user),
        lambda session: publish(session, rule, user),
    )
    assert (code, status_of(engine, rule)) == ("reference_removed", ["approved"])


def test_a_delete_after_a_release_reads_the_impact_again(library):
    engine, first, _, rule, user = library
    token = token_of(engine, first)
    code = second_after_first(
        engine,
        lambda session: publish(session, rule, user),
        lambda session: delete(session, first, token, user),
    )
    assert (code, status_of(engine, rule)) == ("impact_changed", ["released"])


def test_two_deletes_do_not_leave_a_released_rule_with_no_support(library):
    engine, first, second, rule, user = library
    with Session(engine) as session:
        publish(session, rule, user)
        session.commit()
    tokens = {item_id: token_of(engine, item_id) for item_id in (first, second)}
    # Each person read that the rule keeps its other support.
    code = second_after_first(
        engine,
        lambda session: delete(session, first, tokens[first], user),
        lambda session: delete(session, second, tokens[second], user),
    )
    assert (code, status_of(engine, rule)) == ("impact_changed", ["stale", "draft"])
    with Session(engine) as session:
        delete(session, second, token_of(engine, second), user)
        session.commit()
    assert status_of(engine, rule) == ["suspended", "draft"]


def test_two_deletes_of_one_passage_make_one_bin_row(library):
    engine, first, _, _, user = library
    token = token_of(engine, first)
    code = second_after_first(
        engine,
        lambda session: delete(session, first, token, user),
        lambda session: delete(session, first, token, user),
    )
    assert code == "already_deleted"


def test_a_permission_after_a_restore_is_refused(library):
    """The restore removes the block. So the permission has nothing to change."""
    engine, first, _, _, user = library
    with Session(engine) as session:
        bin_id = delete(session, first, token_of(engine, first), user).id
        session.commit()
    code = second_after_first(
        engine,
        lambda session: service.restore(session, bin_id, "Correct.", session.get(User, user)),
        lambda session: service.allow_import(session, bin_id, "Correct.", session.get(User, user)),
    )
    assert code == "not_found"


def test_a_purge_waits_for_a_change_of_a_page(library):
    """The purge must read the new text of the page, and not the text from before the change."""
    engine, item_id, _, _, user = library
    with Session(engine) as session:
        row = session.execute(select(Passage).where(Passage.item_id == item_id)).scalar_one()
        file = SourceFile(
            edition_id=row.edition_id,
            file_name="a.pdf",
            sha256="a" * 64,
            mime="application/pdf",
            size=1,
            storage_path="a.pdf",
        )
        session.add(file)
        session.flush()
        page = Page(
            file_id=file.id,
            number=1,
            image_path="a.png",
            width=1,
            height=1,
            text_layer=row.text_dev,
            text_source="text_layer",
        )
        session.add(page)
        session.flush()
        session.add(PassagePage(passage_item_id=item_id, page_id=page.id, position=1))
        item = delete(session, item_id, token_of(engine, item_id), user)
        bin_id, ref, page_id, more = item.id, row.ref, page.id, f"{row.text_dev}\n{row.iast}"
        token = service.purge_lines(session, bin_id, session.get(User, user)).token
        session.commit()

    def change(session):
        session.get(Page, page_id).text_layer = more
        session.flush()

    code = second_after_first(
        engine,
        change,
        lambda session: service.purge(session, bin_id, ref, token, session.get(User, user)),
    )
    assert code == "purge_changed"
    with Session(engine) as session:
        assert session.get(Page, page_id).text_layer == more


def test_two_purges_do_the_work_one_time(library):
    engine, first, _, _, user = library
    with Session(engine) as session:
        row = delete(session, first, token_of(engine, first), user)
        bin_id, ref = row.id, row.ref
        token = service.purge_lines(session, bin_id, session.get(User, user)).token
        session.commit()

    def purge(session):
        # No page has the passage.
        actor = session.get(User, user)
        service.purge(session, bin_id, ref, token, actor)

    def restore(session):
        service.restore(session, bin_id, "Correct.", session.get(User, user))

    assert second_after_first(engine, purge, restore) == "not_in_bin"
    with Session(engine) as session, pytest.raises(AppError):
        purge(session)
