# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""The study at the same time as a decision of a person.

These tests use real transactions in a separate database, because an audit row stays for all time.
"""

import json

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.modules.auth.models import User
from app.modules.jobs.models import Job
from app.modules.jobs.service import run_one
from app.modules.knowledge.models import Node
from app.modules.knowledge.service import new_version
from app.modules.llm.client import FakeLlm
from app.modules.releases.service import create_release
from app.modules.review.models import Approval, ReviewItem
from app.modules.review.service import decide, judge
from app.modules.search.embed import FakeEmbedder
from app.modules.study import service
from app.modules.study.models import StudyProposal, StudyQuestion, StudyRun, StudySection
from app.modules.texts.models import Passage, Translation
from tests.bin.test_bin import delete, purge
from tests.bin.test_parallel import second_after_first
from tests.conftest import make_user, publish_fixture
from tests.knowledge.test_items import AREA, FIXTURE
from tests.test_migrations import _alembic, empty_database


@pytest.fixture
def started(empty_database):
    """Commit a study of one section. Its job waits."""
    engine = empty_database
    _alembic(engine, "upgrade", "head")
    with Session(engine) as session:
        publish_fixture(session, FIXTURE)
        verse = session.execute(select(Passage).where(Passage.ref == "BG 4.7")).scalar_one()
        author = make_user(session, "developer", totp=True)
        session.execute(text("UPDATE jobs SET status = 'done'"))
        run = service.start_run(session, author, verse.edition_id, 4)
        session.commit()
        return engine, run.id, author.id


def test_a_continue_while_the_worker_reads_a_pause_adds_a_job(started):
    engine, run_id, author_id = started
    with Session(engine) as session:
        service.pause(session, run_id, session.get(User, author_id))
        session.commit()

    def handler(session, payload):
        service.study_section(session, payload, FakeLlm([]), FakeEmbedder())

    second_after_first(
        engine,
        lambda session: run_one(session, {"study_section": handler}),
        lambda session: service.resume(session, run_id, session.get(User, author_id)),
    )
    with Session(engine) as session:
        assert session.get(StudyRun, run_id).status == "running"
        waits = select(Job).where(Job.type == "study_section", Job.status == "queued")
        assert len(session.execute(waits).scalars().all()) == 1


class Echo(FakeLlm):
    """Copy the comment of the section into the understanding."""

    def _chat(self, messages, schema):
        if not self.calls:
            comment = json.loads(messages[1]["content"]).get("comment", "Order falls.")
            self.replies[0] = {"claims": [{"text": comment}]}
        return super()._chat(messages, schema)


def test_a_purge_between_the_first_reads_of_the_job_is_seen(started, monkeypatch):
    """The purge commits immediately before the job counts the purges."""
    engine, _, author_id = started
    with Session(engine) as session:
        verse = session.execute(select(Passage).where(Passage.ref == "BG 4.7")).scalar_one()
        query = select(Translation).where(Translation.passage_item_id == verse.item_id).limit(1)
        gone = session.execute(query).scalar_one()
        words = gone.text
        section = session.execute(select(StudySection)).scalar_one()
        section.comment = words
        row = delete(session, gone, session.get(User, author_id), "translation")
        bin_id = row.id
        superadmin_id = make_user(session, "superadmin", totp=True).id
        payload = session.execute(select(Job.payload).where(Job.type == "study_section")).scalar()
        session.commit()
    count, calls = service._purges, []

    def purge_and_count(session):
        if not calls:
            with Session(engine) as other:
                purge(other, bin_id, "BG 4.7", other.get(User, superadmin_id))
                other.commit()
        calls.append(1)
        return count(session)

    monkeypatch.setattr(service, "_purges", purge_and_count)
    with Session(engine) as session:
        service.study_section(session, payload, Echo([{}, {}, {}]), FakeEmbedder())
        session.commit()
        [section] = session.execute(select(StudySection)).scalars()
        assert len(calls) == 2
        assert words not in str(section.understanding)


# Ruling K102: an edit and a decision at the same time


@pytest.fixture
def proposed(started):
    """Commit a proposal that three experts can edit or approve."""
    engine, _, author_id = started
    with Session(engine) as session:
        replies = [
            {"claims": []},
            {},
            {"rules": [{"label": "Order", "do": {"text": "Protect it.", "passage": 1}}]},
        ]
        [job] = session.execute(
            select(Job).where(Job.type == "study_section", Job.status == "queued")
        ).scalars()
        job.status = "done"
        service.study_section(session, job.payload, FakeLlm(replies), FakeEmbedder())
        experts = [make_user(session, "expert", area=AREA, totp=True) for _ in range(3)]
        review = session.execute(
            select(ReviewItem).where(ReviewItem.item_type == "node", ReviewItem.status == "open")
        ).scalar_one()
        for expert in experts:
            judge(session, review.id, expert, "The verse tells to act.")
        session.commit()
        proposal = session.execute(select(StudyProposal)).scalar_one()
        return engine, proposal.id, review.id, [expert.id for expert in experts]


def data_of(session):
    query = select(Node).join(StudyProposal, StudyProposal.node_item_id == Node.item_id)
    node = session.execute(query.order_by(Node.version.desc()).limit(1)).scalar_one()
    return {**node.data, "do": {**node.data["do"], "text": "Protect the order."}}


def edit(proposal_id, user_id):
    return lambda session: service.edit_proposal(
        session, proposal_id, 1, data_of(session), session.get(User, user_id), None
    )


def approval(review_id, user_id):
    return lambda session: decide(session, review_id, session.get(User, user_id), "approve", None)


def versions(engine):
    """Give the status of each version, and the number of its approvals."""
    approvals = (
        select(func.count(Approval.id))
        .join(ReviewItem, ReviewItem.id == Approval.review_item_id)
        .where(
            ReviewItem.item_id == Node.item_id,
            ReviewItem.version == Node.version,
            Approval.decision == "approve",
        )
        .correlate(Node)
        .scalar_subquery()
    )
    with Session(engine) as session:
        query = select(Node.version, Node.status, approvals).order_by(Node.version)
        items = select(StudyProposal.node_item_id)
        return [tuple(row) for row in session.execute(query.where(Node.item_id.in_(items)))]


def test_an_approval_after_an_edit_does_not_count(proposed):
    engine, proposal_id, review_id, (a, b, _) = proposed
    code = second_after_first(engine, edit(proposal_id, a), approval(review_id, b))
    assert (code, versions(engine)) == ("not_open", [(1, "replaced", 0), (2, "draft", 0)])


def test_an_edit_after_the_first_approval_removes_it(proposed):
    engine, proposal_id, review_id, (a, b, _) = proposed
    code = second_after_first(engine, approval(review_id, b), edit(proposal_id, a))
    assert (code, versions(engine)) == (None, [(1, "replaced", 1), (2, "draft", 0)])


def test_an_edit_after_the_last_approval_is_refused(proposed):
    engine, proposal_id, review_id, (a, b, c) = proposed
    with Session(engine) as session:
        approval(review_id, b)(session)
        session.commit()
    code = second_after_first(engine, approval(review_id, c), edit(proposal_id, a))
    assert (code, versions(engine)) == ("not_open", [(1, "approved", 2)])


def test_two_edits_at_the_same_time_give_one_version(proposed):
    engine, proposal_id, _, (a, b, _) = proposed
    code = second_after_first(engine, edit(proposal_id, a), edit(proposal_id, b))
    assert (code, versions(engine)) == ("stale_version", [(1, "replaced", 0), (2, "draft", 0)])


def test_a_change_after_a_release_keeps_the_released_version(proposed):
    """A developer can change an approved proposal while a superadmin releases it."""
    engine, _, review_id, (_, b, c) = proposed
    with Session(engine) as session:
        for user_id in (b, c):
            approval(review_id, user_id)(session)
        people = [make_user(session, role, totp=True) for role in ("superadmin", "developer")]
        superadmin, developer = (user.id for user in people)
        item_id = session.get(ReviewItem, review_id).item_id
        session.commit()
    code = second_after_first(
        engine,
        lambda session: create_release(
            session, [("node", item_id, 1)], session.get(User, superadmin), None
        ),
        lambda session: new_version(
            session, item_id, 1, data_of(session), session.get(User, developer), None
        ),
    )
    assert (code, versions(engine)) == (None, [(1, "released", 2), (2, "draft", 0)])


def test_two_corrections_at_the_same_time_keep_both_writers(started):
    """Ruling K116: no person who wrote an answer becomes free."""
    engine, _, _ = started
    with Session(engine) as session:
        payload = session.execute(select(Job.payload).where(Job.type == "study_section")).scalar()
        replies = [{"claims": []}, {"what": "What?"}, {"answers": []}, {}]
        service.study_section(session, payload, FakeLlm(replies), FakeEmbedder())
        question_id = session.execute(select(StudyQuestion.id)).scalar_one()
        a, b = (make_user(session, "expert", area=AREA, totp=True).id for _ in range(2))
        session.commit()

    def correct(user_id, words):
        return lambda session: service.decide_question(
            session, question_id, session.get(User, user_id), "correct", words
        )

    code = second_after_first(engine, correct(a, "Protect it"), correct(b, "Protect it."))
    with Session(engine) as session:
        row = session.get(StudyQuestion, question_id)
        assert (code, row.correction, row.writer_ids) == (None, "Protect it.", [a, b])
