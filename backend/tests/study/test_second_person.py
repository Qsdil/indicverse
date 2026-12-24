# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""A second person always approves: no way around the authors (Rulings K110 and K111)."""

import pytest
from sqlalchemy import event, select

from app.errors import AppError
from app.modules.auth.models import UserRole
from app.modules.knowledge import updates
from app.modules.knowledge.links import new_link_version
from app.modules.knowledge.models import Link, Node
from app.modules.knowledge.service import new_version
from app.modules.releases.service import create_release
from app.modules.review.models import ReviewItem
from app.modules.review.service import authors, check_judged, decide, get_item, judge, list_items
from app.modules.study import service
from app.modules.study.models import StudyLink, StudyProposal, StudyQuestion, StudySection
from tests.bin.test_bin import delete, purge
from tests.conftest import login_as
from tests.knowledge.test_items import (  # pytest fixtures
    AREA,
    approve,
    author,
    error_code,
    expert,
    make,
    passage,
    published,
    release,
    releaser,
    review_of,
    reviewer,
    rule_data,
)
from tests.knowledge.test_links import link_review, people
from tests.study.test_edit import NOT_AUTHOR, changed, newest, person, proposal
from tests.study.test_study import (  # pytest fixtures
    JUDGEMENT,
    ONE_CLAIM,
    chapter,
    far,
    judged,
    link_reply,
    proposed,
    questions_of,
    replies,
    rule,
    run,
    sections,
    studied,
    study,
    with_link,
)

NOT_INDEPENDENT = (403, "releaser_not_independent")


@pytest.fixture
def starter(db, author):
    """The person who starts the run is also an expert and a superadmin."""
    db.add(UserRole(user_id=author.id, role="expert", area=AREA))
    db.add(UserRole(user_id=author.id, role="superadmin"))
    db.flush()
    return author


def also_superadmin(db, *persons):
    db.add_all(UserRole(user_id=each.id, role="superadmin") for each in persons)
    db.flush()


def blocked(db, review, *persons):
    for actor in persons:
        call = lambda actor=actor: decide(db, review.id, actor, "approve", None)  # noqa: E731
        assert error_code(call) == NOT_AUTHOR


def reasons(db, review, user):
    return sorted(authors(db, review).get(user.id, ())) or None


# W1: `keep_both` makes a separate item


def keep_both(db, node, editor, chooser, data=None):
    """`editor` writes the draft of an update of a released item. `chooser` makes it separate."""
    note = {"trigger": "expert_note", "kind": "adds_condition"}
    first = updates.propose_update(db, node.item_id, evidence="One.", actor=chooser, **note)
    text = changed(node, "The text of the editor.")
    updates.decide_update(db, first.id, "edit", editor, "Clearer.", text)
    before = set(db.execute(select(Node.item_id)).scalars())
    second = updates.propose_update(db, node.item_id, evidence="Two.", actor=chooser, **note)
    db.refresh(first)
    second.draft_version = first.draft_version
    db.flush()
    updates.decide_update(db, second.id, "keep_both", chooser, "Two schools.", data)
    return db.execute(select(Node).where(Node.item_id.not_in(before))).scalar_one()


@pytest.mark.parametrize("has_data", [True, False])
def test_keep_both_of_a_study_item_keeps_all_its_authors(db, starter, proposal, releaser, has_data):
    a, b, c, d, e = (person(db) for _ in range(5))
    old = newest(db, proposal)
    judged(db, a)
    node = service.edit_proposal(db, proposal.id, 1, changed(old), a, None)
    approve(db, node, d, e)
    release(db, node, releaser)
    data = changed(node, "The text of the editor.") if has_data else None
    new = keep_both(db, node, b, c, data)
    assert new.data["do"]["text"] == "The text of the editor."
    review = review_of(db, new)
    blocked(db, review, starter, a, b, c)
    assert [reasons(db, review, each) for each in (c, a, b)] == [
        ["author"],
        ["source_item"],
        ["source_item"],
    ]
    assert reasons(db, review, starter) == ["source_item", "study_starter"]
    approve(db, new, d, e)
    also_superadmin(db, a, b, c)
    for actor in (starter, a, b, c):
        assert error_code(lambda actor=actor: release(db, new, actor)) == NOT_INDEPENDENT
    release(db, new, releaser)
    # The authors of the separate item also stay after its release.
    f, g, developer = person(db), person(db), person(db, "developer")
    second = new_version(db, new.item_id, 1, new.data, developer, None)
    blocked(db, review_of(db, second), starter, a, b, c, developer)
    # The authors also stay in a separate item of the separate item.
    last = keep_both(db, new, f, g)
    blocked(db, review_of(db, last), starter, a, b, c, developer, f, g)


def test_keep_both_of_each_item_keeps_its_authors(db, author, passage, people, releaser):
    """Ruling K110 is not only about the study."""
    a, b, c = (person(db) for _ in range(3))
    db.add(UserRole(user_id=author.id, role="expert", area=AREA))
    node = published(db, author, *people, data=rule_data(do={"text": "Speak."}))
    new = keep_both(db, node, a, b)
    blocked(db, review_of(db, new), author, a, b)
    # The page does not ask an author for a judgement that they cannot give.
    assert get_item(db, review_of(db, new).id, a)["judgement_needed"] is False
    approve(db, new, c, people[1])
    assert new.status == "approved"


def test_keep_both_keeps_the_request_for_an_expert(db, author, reviewer, expert, releaser):
    math = [person(db, "reviewer", "mathematics"), person(db, "expert", "mathematics")]
    said = {"what": {"text": "One."}, "do": {"text": "One."}}
    node = make(db, author, type="claim", data=said, area="mathematics")
    approve(db, node, math[0])
    release(db, node, releaser)
    note = {"trigger": "expert_note", "kind": "adds_condition", "data": {"what": {"text": "Two."}}}
    row = updates.propose_update(db, node.item_id, evidence="One.", actor=author, **note)
    updates.decide_update(db, row.id, "ask_expert", math[0], "Which school?")
    updates.decide_update(db, row.id, "keep_both", math[0], "Two schools.")
    new = db.execute(select(Node).where(Node.item_id != node.item_id)).scalar_one()
    review = review_of(db, new)
    assert (review.risk, review.required_approvals) == ("high", 2)


# W2: the links of a study


@pytest.fixture
def typed(db, starter, run, far):
    """An expert gave the type of a relation. Give the expert, the row, and the draft link."""
    study(db, with_link(type="not_sure"))
    row = db.execute(select(StudyLink)).scalar_one()
    chooser = person(db)
    judged(db, chooser)
    service.decide_link(db, row.id, chooser, "accept", "variant_of")
    return chooser, row, db.execute(select(Link)).scalar_one()


def next_version(db, link, actor, **fields):
    names = ("from_item_id", "to_item_id", "type", "weight", "evidence_passage_id")
    values = {name: getattr(link, name) for name in names} | fields
    return new_link_version(db, link.item_id, link.version, actor, "Clearer.", **values)


def newest_review(db, link):
    query = select(ReviewItem).where(
        ReviewItem.item_type == "link",
        ReviewItem.item_id == link.item_id,
        ReviewItem.version == link.version,
    )
    return db.execute(query).scalar_one()


def publish_link(db, link, releaser, *approvers):
    for actor in approvers:
        decide(db, newest_review(db, link).id, actor, "approve", None)
    return create_release(db, [("link", link.item_id, link.version)], releaser, None)


def test_the_starter_and_the_chooser_cannot_approve_a_study_link(db, starter, typed, releaser):
    chooser, _, link = typed
    review = link_review(db, link)
    blocked(db, review, starter, chooser)
    assert reasons(db, review, starter) == ["study_starter"]
    assert reasons(db, review, chooser) == ["author"]
    d, e = person(db), person(db)
    for actor in (d, e):
        decide(db, review.id, actor, "approve", None)
    also_superadmin(db, chooser)
    for actor in (starter, chooser):
        call = lambda actor=actor: create_release(  # noqa: E731
            db, [("link", link.item_id, 1)], actor, None
        )
        assert error_code(call) == NOT_INDEPENDENT


def test_the_authors_of_a_study_link_stay_after_a_release(db, starter, typed, releaser):
    chooser, _, link = typed
    d, e, developer = person(db), person(db), person(db, "developer")
    new = next_version(db, link, developer, type="supports")
    publish_link(db, new, releaser, d, e)
    last = next_version(db, new, person(db, "developer"), type="bridges_to")
    also_superadmin(db, developer)
    blocked(db, newest_review(db, last), starter, chooser, developer)


def test_a_purge_does_not_remove_the_starter_of_a_link(db, starter, typed, chapter, people):
    """The purge removes the text of the relation, but not its authors."""
    _, row, link = typed
    link_id = link.item_id
    gone = delete(db, chapter, starter)
    purge(db, gone.id, chapter.ref, people[2])
    db.expire_all()
    [kept] = db.execute(select(StudyLink)).scalars()
    assert (kept.link_item_id, kept.reason, kept.words_from, kept.words_to) == (link_id, "", "", "")
    review = db.execute(
        select(ReviewItem).where(ReviewItem.item_type == "link", ReviewItem.item_id == link_id)
    ).scalar_one()
    assert reasons(db, review, starter) == ["study_starter"]


# W3: the writer of a comment or of a corrected answer


def questions_of_all(db):
    return db.execute(select(StudyQuestion)).scalars().all()


def again(db, comment=None, actor=None):
    """Repeat the section, and study it with one claim and one link."""
    [section] = db.execute(
        select(StudySection).order_by(StudySection.pass_number.desc()).limit(1)
    ).scalars()
    return service.repeat_section(db, section.id, actor, comment)


def test_the_writer_of_a_comment_cannot_approve_the_result(
    request, db, starter, run, studied, releaser
):
    request.getfixturevalue("far")
    writer, other, c, d = (person(db) for _ in range(4))
    judged(db, writer, other)
    again(db, "Write exactly: right order can become weak.", writer)
    study(db, with_link())
    [node] = [row for row in proposed(db) if row.type == "claim"]
    link = db.execute(select(Link)).scalar_one()
    for review in (review_of(db, node), link_review(db, link)):
        blocked(db, review, writer, starter)
        assert reasons(db, review, writer) == ["study_comment"]
        assert reasons(db, review, other) is None
    approve(db, node, c, d)
    also_superadmin(db, writer)
    assert error_code(lambda: release(db, node, writer)) == NOT_INDEPENDENT
    release(db, node, releaser)
    # Also after a release, and for a new version of a different person.
    new = new_version(db, node.item_id, 1, node.data, person(db, "developer"), None)
    blocked(db, review_of(db, new), writer)


def test_the_writer_of_a_corrected_answer_cannot_approve_the_result(db, run, studied):
    writer, decider, other = person(db), person(db), person(db)
    judged(db, writer, decider, other)
    row = questions_of(db)["what"]
    service.decide_question(db, row.id, writer, "correct", "Protect it as a king.")
    again(db, None, decider)
    study(db, replies(proposals={"rules": [rule("Protect the order as a king.")]}))
    new = proposed(db)[-1]
    blocked(db, review_of(db, new), writer)
    # The person who only started the repeat wrote no text.
    assert reasons(db, review_of(db, new), decider) is None
    # A later decision on the answer does not change who wrote the text of this pass.
    judge(db, review_of(db, new).id, other, JUDGEMENT)
    service.decide_question(db, row.id, other, "correct", "Different words.")
    blocked(db, review_of(db, new), writer)
    # The next pass uses the new answer. The first writer stays an author (Ruling K116).
    judge(db, review_of(db, new).id, decider, JUDGEMENT)
    again(db, "Shorter.", decider)
    study(db, replies(proposals={"rules": [rule("Different words of the rule.")]}))
    last = review_of(db, proposed(db)[-1])
    blocked(db, last, decider, other, writer)


@pytest.mark.parametrize("between", [None, "approve", "reject"])
def test_each_writer_of_a_corrected_answer_stays_an_author(db, run, studied, between):
    """Ruling K116: a second correction can have the words of the first one."""
    first, decider, last, free = (person(db) for _ in range(4))
    judged(db, first, decider, last)
    row = questions_of(db)["what"]
    service.decide_question(db, row.id, first, "correct", "Protect it as a king")
    if between is not None:
        service.decide_question(db, row.id, decider, between, None)
    service.decide_question(db, row.id, last, "correct", "Protect it as a king.")
    again(db, None, last)
    study(db, replies(proposals={"rules": [rule("Protect the order as a king.")]}))
    review = review_of(db, proposed(db)[-1])
    blocked(db, review, first, last)
    assert reasons(db, review, first) == ["study_comment"]
    # An approval or a rejection is not a text.
    assert reasons(db, review, decider) is None
    assert reasons(db, review, free) is None


@pytest.mark.parametrize("by", ["comment", "correction"])
def test_the_writers_of_a_pass_stay_authors_of_the_next_pass(db, run, studied, by):
    """A person can write the comment again, or correct an answer that came from it."""
    first, last, free = (person(db) for _ in range(3))
    judged(db, first, last, free)
    again(db, "Protect it as a king", first)
    answers = [{"question": 1, "answer": "Protect it as a king"}]
    study(db, replies(questions={"what": "What?"}, answers=answers))
    if by == "correction":
        [row] = [each for each in questions_of_all(db) if each.answer == "Protect it as a king"]
        service.decide_question(db, row.id, last, "correct", "Protect it as a king.")
    again(db, "Protect it as a king." if by == "comment" else None, last)
    study(db, replies(proposals={"rules": [rule("Protect the order as a king.")]}))
    review = review_of(db, proposed(db)[-1])
    blocked(db, review, first, last)
    assert reasons(db, review, free) is None


def test_the_comment_of_a_failed_pass_keeps_its_writer(db, run, studied):
    writer, repeater = person(db), person(db)
    judged(db, writer, repeater)
    again(db, "Write exactly this.", writer)
    study(db, ["no json", "no json"])
    new = again(db, None, repeater)
    assert new.comment == "Write exactly this."
    study(db, replies(proposals={"rules": [rule("Write exactly this.")]}))
    review = review_of(db, proposed(db)[-1])
    blocked(db, review, writer)
    assert reasons(db, review, repeater) is None


def test_a_comment_does_not_block_the_items_of_the_other_passes(db, run, studied):
    writer = person(db)
    judged(db, writer)
    [old] = proposed(db)
    decide(db, review_of(db, old).id, person(db), "approve", None)
    assert reasons(db, review_of(db, old), writer) is None


# N1 and N3


def test_an_edit_with_no_evidence_keeps_the_judgement(client, db, proposal, chapter):
    a, b = person(db), person(db)
    judged(db, a)
    data = {**changed(newest(db, proposal)), "evidence_groups": []}
    data["do"] = {"text": "My own text.", "label": "INFERENCE", "passage_item_id": None}
    node = service.edit_proposal(db, proposal.id, 1, data, a, None)
    review = review_of(db, node)
    assert error_code(lambda: check_judged(db, review.id, b)) == (409, "judgement_required")
    shown = get_item(db, review.id, b)
    assert (shown["judgement_needed"], shown["text"]["data"], shown["no_source"]) == (
        True,
        None,
        False,
    )
    # The reader gets the verses of the section, as the study shows them.
    assert [source["ref"] for source in shown["sources"]] == ["BG 4.7"]
    login_as(client, b)
    [version] = client.get(f"/api/v1/knowledge/{node.code}").json()["versions"][-1:]
    assert version["source_passage_ids"] == [str(chapter.item_id)]
    judge(db, review.id, b, JUDGEMENT)
    check_judged(db, review.id, b)


def test_a_copy_with_no_evidence_keeps_the_judgement(db, starter, proposal, releaser):
    b, c, d, e, f = (person(db) for _ in range(5))
    node = newest(db, proposal)
    approve(db, node, d, e)
    release(db, node, releaser)
    data = {**changed(node), "evidence_groups": []}
    data["do"] = {"text": "My own text.", "label": "INFERENCE", "passage_item_id": None}
    new = keep_both(db, node, b, c, data)
    review = review_of(db, new)
    assert error_code(lambda: check_judged(db, review.id, f)) == (409, "judgement_required")


def test_a_study_link_with_no_evidence_keeps_the_judgement(db, typed):
    _, _, link = typed
    new = next_version(db, link, person(db, "developer"), evidence_passage_id=None)
    review = newest_review(db, new)
    call = lambda: check_judged(db, review.id, person(db))  # noqa: E731
    assert error_code(call) == (409, "judgement_required")


def test_a_change_of_an_approved_proposal_keeps_the_high_risk(db, author, studied):
    math = [person(db, role, "mathematics") for role in ("reviewer", "expert")]
    node = make(db, author, type="claim", area="mathematics")
    db.add(
        StudyProposal(
            section_id=studied.id,
            kind="claim",
            node_item_id=node.item_id,
            node_version=1,
            evidence_hash="x",
        )
    )
    db.flush()
    assert review_of(db, node).risk == "normal"
    decide(db, review_of(db, node).id, math[0], "ask_expert", "Which school?")
    approve(db, node, *math)
    assert node.status == "approved"
    new = new_version(db, node.item_id, 1, {}, person(db, "developer"), None)
    assert (review_of(db, new).risk, review_of(db, new).required_approvals) == ("high", 2)


def test_a_new_text_of_a_verse_keeps_the_high_risk_of_the_draft(db, author, passage, releaser):
    math = [person(db, role, "mathematics") for role in ("reviewer", "expert")]
    data = {"evidence_groups": [[str(passage.item_id)]]}
    node = make(db, author, type="claim", area="mathematics", data=data)
    approve(db, node, math[0])
    release(db, node, releaser)
    draft = new_version(db, node.item_id, 1, data, author, None)
    decide(db, review_of(db, draft).id, math[0], "ask_expert", "Which school?")
    updates.mark_dependents_stale(db, passage.item_id, "The verse changed.")
    query = select(Node).where(Node.item_id == node.item_id, Node.version == 3)
    review = review_of(db, db.execute(query).scalar_one())
    assert (review.risk, review.required_approvals) == ("high", 2)


# The API


def told(db, review, user):
    """Give the fields of the review item. The approval must agree with them."""
    shown = get_item(db, review.id, user)
    found = shown["can_decide"], shown["cannot_decide_reason"]
    with db.begin_nested() as point:
        try:
            decide(db, review.id, user, "approve", None)
            result = (True, None)
        except AppError as error:
            result = (False, (error.extra or {})["reason"])
        point.rollback()
    db.expire_all()
    assert found == result
    return found[1]


def test_the_fields_of_a_proposal_agree_with_the_approval(db, starter, proposal, releaser):
    a, b, c, d, e = (person(db) for _ in range(5))
    old = newest(db, proposal)
    judged(db, a)
    node = service.edit_proposal(db, proposal.id, 1, changed(old), a, None)
    review = review_of(db, node)
    assert told(db, review_of(db, old), d) == "not_open"
    assert told(db, review, starter) == "study_starter"
    assert told(db, review, a) == "author"
    assert told(db, review, person(db, "reviewer", "mathematics")) == "forbidden"
    assert told(db, review, d) is None
    decide(db, review.id, d, "approve", None)
    assert told(db, review, d) == "already_decided"
    decide(db, review.id, e, "approve", None)
    release(db, node, releaser)
    copy = keep_both(db, node, b, c)
    assert told(db, review_of(db, copy), a) == "source_item"
    newer = new_version(db, copy.item_id, 1, copy.data, person(db, "developer"), None)
    assert told(db, review_of(db, newer), c) == "earlier_version"


def test_the_fields_of_the_study_agree_with_the_approval(request, db, starter, run, studied):
    request.getfixturevalue("far")
    writer, chooser, other = (person(db) for _ in range(3))
    stranger = person(db, "reviewer", "mathematics")
    judged(db, writer, chooser, other)
    again(db, "Write exactly: right order can become weak.", writer)
    study(db, with_link(type="not_sure"))
    row = db.execute(select(StudyLink)).scalar_one()
    [node] = [each for each in proposed(db) if each.type == "claim"]
    judge(db, review_of(db, node).id, chooser, JUDGEMENT)

    def shown(user, name):
        [found] = service.show_section(db, row.section_id, user)[name]
        return found["can_decide"], found["cannot_decide_reason"]

    # A relation with no type has no review. Its decision has its own route.
    for user, reason in (
        (starter, "study_starter"),
        (stranger, "forbidden"),
        (chooser, None),
    ):
        assert shown(user, "links") == (reason is None, reason)
        if reason is not None:
            call = lambda user=user: service.decide_link(  # noqa: E731
                db, row.id, user, "accept", "supports"
            )
            assert error_code(call)[1] == (
                "author_cannot_approve" if reason == "study_starter" else reason
            )
    service.decide_link(db, row.id, chooser, "accept", "variant_of")
    link = db.execute(select(Link)).scalar_one()
    for name, review in (("proposals", review_of(db, node)), ("links", link_review(db, link))):
        expected = {
            starter: "study_starter",
            writer: "study_comment",
            chooser: "author" if name == "links" else None,
            stranger: "forbidden",
            other: None,
        }
        for user, reason in expected.items():
            assert told(db, review, user) == reason
            assert shown(user, name) == (reason is None, reason)


def test_the_fields_of_an_answer_agree_with_the_decision(db, starter, run, studied):
    other = person(db)
    judged(db, other)
    row = questions_of(db)["what"]
    for user, reason, error in (
        (starter, "study_starter", "author_cannot_approve"),
        (person(db, "reviewer", "mathematics"), "forbidden", "forbidden"),
        (other, None, None),
    ):
        shown = service.show_section(db, row.section_id, user)["questions"]
        assert {(each["can_decide"], each["cannot_decide_reason"]) for each in shown} == {
            (reason is None, reason)
        }
        call = lambda user=user: service.decide_question(  # noqa: E731
            db, row.id, user, "approve", None
        )
        if error is None:
            call()
        else:
            assert error_code(call) == (403, error)
    # A person can change the decision on an answer.
    [again_shown] = [
        each
        for each in service.show_section(db, row.section_id, other)["questions"]
        if each["id"] == row.id
    ]
    assert (again_shown["status"], again_shown["can_decide"]) == ("approved", True)
    service.decide_question(db, row.id, other, "reject", None)


def test_a_closed_relation_and_a_closed_proposal_have_no_decision(db, run, far, releaser):
    study(db, with_link(type="not_sure"))
    row = db.execute(select(StudyLink)).scalar_one()
    a, b = person(db), person(db)
    judged(db, a, b)

    def shown(name):
        [found] = service.show_section(db, row.section_id, b)[name]
        return found["can_decide"], found["cannot_decide_reason"]

    service.decide_link(db, row.id, a, "reject", None)
    assert shown("links") == (False, "already_decided")
    call = lambda: service.decide_link(db, row.id, b, "reject", None)  # noqa: E731
    assert error_code(call) == (409, "already_decided")
    [node] = proposed(db)
    decide(db, review_of(db, node).id, a, "reject", "Not correct.")
    assert shown("proposals") == (False, "not_open")
    assert told(db, review_of(db, node), b) == "not_open"


def test_the_section_of_the_api_gives_the_fields(client, db, starter, run, far):
    answers = [{"question": 1, "answer": "Order.", "label": "PAGE", "sources": [1]}]
    study(db, replies([], {"what": "What?"}, answers, ONE_CLAIM, [link_reply()]))
    login_as(client, starter)
    [row] = sections(db, run)
    section = client.get(f"/api/v1/study-sections/{row.id}").json()
    for name in ("questions", "proposals", "links"):
        assert section[name]
        for shown in section[name]:
            assert (shown["can_decide"], shown["cannot_decide_reason"]) == (False, "study_starter")


def test_the_api_gives_the_fields_of_the_present_user(client, db, starter, typed):
    _, _, link = typed
    headers = login_as(client, starter)
    url = f"/api/v1/review/{link_review(db, link).id}"
    shown = client.get(url).json()
    assert (shown["can_decide"], shown["cannot_decide_reason"]) == (False, "study_starter")
    answer = client.post(f"{url}/decision", json={"decision": "approve"}, headers=headers)
    assert (answer.status_code, answer.json()["error"]["code"]) == NOT_AUTHOR
    assert answer.json()["reason"] == "study_starter"


def test_the_list_needs_a_constant_number_of_queries(db, author):
    def count():
        found = []

        def add(connection, cursor, statement, *args):
            found.append(statement)

        db.expire_all()
        event.listen(db.connection(), "before_cursor_execute", add)
        try:
            shown = list_items(db, "open", None, viewer=author)
        finally:
            event.remove(db.connection(), "before_cursor_execute", add)
        return len(shown), len(found)

    make(db, author)
    one, queries = count()
    for _ in range(5):
        make(db, author)
    assert count() == (one + 5, queries)
