import signal
import threading
import uuid

import pytest
from sqlalchemy import create_engine, delete, event, func, select, text
from sqlalchemy.orm import Session

from app import worker
from app.modules.jobs import service
from app.modules.jobs.models import Job
from app.modules.jobs.service import MAX_ATTEMPTS, JobFailed, enqueue, on_failure, run_one
from app.worker import run_iteration, tick, verify_due
from tests.conftest import TEST_DATABASE_URL


def _ok(session, payload):
    session.execute(text("SELECT 1"))


def _fail(session, payload):
    raise RuntimeError("boom")


def _make_due(db, job):
    """Move run_after back. now() is fixed inside the test transaction."""
    job.run_after = func.now() - text("interval '1 second'")
    db.flush()
    db.refresh(job)


def test_run_after_has_only_the_default_of_the_database(db):
    """A job without run_after gets the time of the database, not the time of the program (m69)."""
    job = Job(type="plain", payload={}, status="queued")
    db.add(job)
    db.flush()
    db.refresh(job)
    assert job.run_after == db.execute(select(func.now())).scalar_one()


def test_enqueue_adds_queued_job(db):
    job = enqueue(db, "embed_items", {"items": []})
    assert job.id is not None
    assert (job.status, job.attempts, job.error) == ("queued", 0, None)
    assert job.payload == {"items": []}
    assert job.run_after is not None


def test_run_one_marks_done(db):
    job = enqueue(db, "ok", {"a": 1})
    seen = []
    first_updated = job.updated_at

    def handler(session, payload):
        seen.append(payload)

    result = run_one(db, {"ok": handler})
    assert result.id == job.id
    assert seen == [{"a": 1}]
    assert job.status == "done"
    assert job.updated_at >= first_updated


def test_run_one_returns_none_when_no_job(db):
    assert run_one(db, {"ok": _ok}) is None


def test_run_one_skips_job_that_is_not_due(db):
    job = enqueue(db, "ok", {})
    job.run_after = func.now() + text("interval '1 hour'")
    db.flush()
    assert run_one(db, {"ok": _ok}) is None


WAITS = [30, 60, 120, 240, 480, 960, 1920, 3600, 3600]


def test_failed_job_retries_then_fails(db):
    job = enqueue(db, "bad", {})
    for attempt, wait in enumerate(WAITS, start=1):
        result = run_one(db, {"bad": _fail})
        assert result.id == job.id
        assert job.status == "queued"
        assert job.attempts == attempt
        assert job.error == "RuntimeError: boom"
        # A slow computer needs more time. So each wait is longer, with a maximum of one hour.
        delay = db.execute(
            select(func.extract("epoch", Job.run_after - func.clock_timestamp())).where(
                Job.id == job.id
            )
        ).scalar_one()
        assert float(delay) == pytest.approx(wait, abs=2)
        assert run_one(db, {"bad": _fail}) is None
        _make_due(db, job)
    run_one(db, {"bad": _fail})
    assert job.status == "failed"
    assert job.attempts == 10
    _make_due(db, job)
    assert run_one(db, {"bad": _fail}) is None


def test_a_job_that_waits_does_not_stop_the_other_jobs(db):
    bad = enqueue(db, "bad", {})
    run_one(db, {"bad": _fail, "ok": _ok})
    other = enqueue(db, "ok", {})
    assert run_one(db, {"bad": _fail, "ok": _ok}).id == other.id
    assert (bad.status, other.status) == ("queued", "done")


class _Stop(BaseException):
    """The process stops in the handler, for example because the memory is full."""


def test_a_stop_of_the_process_counts_as_an_attempt():
    own = create_engine(TEST_DATABASE_URL)
    kind = f"stop-test-{uuid.uuid4().hex}"
    calls = []

    def stop(session, payload):
        calls.append(payload)
        raise _Stop

    def row(session):
        return session.execute(select(Job).where(Job.type == kind)).scalar_one()

    try:
        with Session(own) as setup:
            enqueue(setup, kind, {})
            setup.commit()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            with Session(own) as session, pytest.raises(_Stop):
                run_one(session, {kind: stop})
            with Session(own) as session:
                assert (row(session).status, row(session).attempts) == ("queued", attempt)
                # The job does not start again immediately.
                assert run_one(session, {kind: stop}) is None
                _make_due(session, row(session))
                session.commit()
        with Session(own) as session:
            job = run_one(session, {kind: stop})
            session.commit()
            assert (job.status, job.attempts, len(calls)) == ("failed", MAX_ATTEMPTS, MAX_ATTEMPTS)
            assert job.error == "The worker stopped during the job."
    finally:
        with Session(own) as cleanup:
            cleanup.execute(delete(Job).where(Job.type == kind))
            cleanup.commit()
        own.dispose()


def test_the_retry_wait_starts_when_the_job_fails(db):
    """A timeout of the embedding service takes 60 seconds. It must not use up the wait."""
    job = enqueue(db, "slow", {})

    def handler(session, payload):
        session.execute(text("SELECT pg_sleep(3)"))
        raise RuntimeError("timeout")

    run_one(db, {"slow": handler})
    delay = db.execute(
        select(func.extract("epoch", Job.run_after - func.clock_timestamp())).where(
            Job.id == job.id
        )
    ).scalar_one()
    assert float(delay) == pytest.approx(30, abs=1)


def test_error_text_is_cut_to_2000_characters(db):
    job = enqueue(db, "bad", {})

    def handler(session, payload):
        raise ValueError("x" * 5000)

    run_one(db, {"bad": handler})
    assert len(job.error) == 2000
    assert job.error.startswith("ValueError: xxx")


def test_unknown_job_type_fails_at_once(db):
    job = enqueue(db, "nothing", {})
    run_one(db, {"ok": _ok})
    assert job.status == "failed"
    assert job.error == "unknown job type"


def test_handler_error_rolls_back_only_handler_work(db):
    marker = enqueue(db, "ok", {})
    other = Job(type="keep", payload={}, status="done")
    job = enqueue(db, "bad", {})
    db.add(other)
    db.flush()

    def handler(session, payload):
        session.add(Job(type="lost", payload={}, status="done"))
        session.flush()
        raise RuntimeError("boom")

    _make_due(db, marker)
    marker.status = "done"
    db.flush()
    run_one(db, {"bad": handler})
    assert job.status == "queued"
    assert job.attempts == 1
    types = set(db.execute(select(Job.type)).scalars())
    assert "lost" not in types
    assert "keep" in types


def test_two_workers_do_not_take_same_job(engine):
    # SKIP LOCKED needs two transactions, so this test does not use the rollback fixture.
    own = create_engine(TEST_DATABASE_URL)
    kind = f"lock-test-{uuid.uuid4().hex}"
    try:
        with Session(own) as setup:
            enqueue(setup, kind, {})
            setup.commit()
        with Session(own) as first, Session(own) as second:
            seen = []
            blocker = []

            def handler(session, payload):
                seen.append("first")
                # The first job holds its lock now. The second worker runs inside the handler.
                blocker.append(run_one(second, {kind: lambda s, p: seen.append("second")}))

            taken = run_one(first, {kind: handler})
            assert taken is not None
            assert blocker == [None]
            assert seen == ["first"]
    finally:
        with Session(own) as cleanup:
            cleanup.execute(delete(Job).where(Job.type == kind))
            cleanup.commit()
        own.dispose()


class _Keep:
    """Wrap a session so that leaving the block does not close the fixture session."""

    def __init__(self, session):
        self.session = session

    def __enter__(self):
        return self.session

    def __exit__(self, *args):
        return False


def _factory(db):
    return lambda: _Keep(db)


def test_tick_runs_one_job_and_commits(db):
    job = enqueue(db, "ok", {})
    assert tick(_factory(db), {"ok": _ok}) is True
    assert job.status == "done"
    assert tick(_factory(db), {"ok": _ok}) is False


def test_verify_due_runs_each_600_seconds(db, monkeypatch):
    calls = []
    monkeypatch.setattr("app.worker.verify_all_releases", lambda session: calls.append(1) or [])

    last = verify_due(_factory(db), now=1000.0, last=1000.0)
    assert (last, calls) == (1000.0, [])
    last = verify_due(_factory(db), now=1599.0, last=last)
    assert (last, calls) == (1000.0, [])
    last = verify_due(_factory(db), now=1600.0, last=last)
    assert (last, calls) == (1600.0, [1])


def test_run_iteration_verifies_when_tick_raises(db, monkeypatch):
    calls = []
    monkeypatch.setattr("app.worker.verify_all_releases", lambda s: calls.append(1) or [])

    def bad_tick(factory, handlers):
        raise RuntimeError("tick broke")

    monkeypatch.setattr("app.worker.tick", bad_tick)
    ran, last = run_iteration(_factory(db), {}, now=1600.0, last=1000.0, stopping=lambda: False)
    assert (ran, last, calls) == (False, 1600.0, [1])


def test_run_iteration_advances_last_when_verify_raises(db, monkeypatch):
    def broken(session):
        raise RuntimeError("verify broke")

    monkeypatch.setattr("app.worker.verify_all_releases", broken)
    ran, last = run_iteration(_factory(db), {}, now=1600.0, last=1000.0, stopping=lambda: False)
    assert last == 1600.0


def test_a_verify_error_is_in_the_log(db, caplog):
    def broken(session):
        raise RuntimeError("verify broke")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("app.worker.verify_all_releases", broken)
        verify_due(_factory(db), now=1600.0, last=1000.0)
    assert "Release verification error" in caplog.text
    assert "verify broke" in caplog.text


def test_the_failed_releases_are_in_the_log(db, caplog, monkeypatch):
    monkeypatch.setattr("app.worker.verify_all_releases", lambda session: ["release-1"])
    verify_due(_factory(db), now=1600.0, last=1000.0)
    assert "Releases that failed verification: ['release-1']" in caplog.text


def test_the_embed_handler_loads_the_model_and_embeds_the_items(monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "load_model", lambda: calls.append("load"))
    monkeypatch.setattr(worker, "get_worker_embedder", lambda: "embedder")
    monkeypatch.setattr(
        worker, "embed_items", lambda session, payload, embedder: calls.append((payload, embedder))
    )
    handler = worker.HANDLERS["embed_items"]
    handler("session", {"items": []})
    assert calls == ["load", ({"items": []}, "embedder")]


def test_main_runs_until_a_stop_signal(monkeypatch, caplog):
    """The loop sleeps when no job ran. A SIGTERM ends it after the step (m65, m70)."""
    steps = []
    sleeps = []

    def step(factory, handlers, now, last, stopping):
        steps.append(stopping())
        if len(steps) == 2:
            signal.raise_signal(signal.SIGTERM)
        return False, last

    monkeypatch.setattr(worker, "run_iteration", step)
    monkeypatch.setattr(worker.time, "sleep", sleeps.append)
    caplog.set_level("INFO")
    old = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    try:
        assert worker.main() == 0
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)
    # The first step ran no job, so the loop sleeps. The second step stops the loop at once.
    assert (steps, sleeps) == ([False, False], [worker.IDLE_SECONDS])
    assert "Worker stopped" in caplog.text


def test_run_iteration_skips_verify_when_stopping(db, monkeypatch):
    calls = []
    monkeypatch.setattr("app.worker.verify_all_releases", lambda s: calls.append(1) or [])
    ran, last = run_iteration(_factory(db), {}, now=1600.0, last=1000.0, stopping=lambda: True)
    assert (last, calls) == (1000.0, [])


def test_run_iteration_deletes_the_expired_drafts_on_the_same_clock(db, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr("app.worker.verify_all_releases", lambda session: [])
    monkeypatch.setattr("app.worker.expire_drafts", lambda session: calls.append(1))
    step = lambda now, last: run_iteration(_factory(db), {}, now, last, lambda: False)  # noqa: E731
    assert step(1599.0, 1000.0) == (False, 1000.0)
    assert calls == []
    assert step(1600.0, 1000.0) == (False, 1600.0)
    assert calls == [1]

    def broken(session):
        raise RuntimeError("expire broke")

    # An error in one of the two steps does not stop the other one.
    monkeypatch.setattr("app.worker.expire_drafts", broken)
    assert step(2200.0, 1600.0) == (False, 2200.0)
    assert "Draft expiry error" in caplog.text
    monkeypatch.setattr("app.worker.expire_drafts", lambda session: calls.append(2))
    monkeypatch.setattr("app.worker.verify_all_releases", broken)
    assert step(2800.0, 2200.0) == (False, 2800.0)
    assert calls == [1, 2]


def test_error_text_has_no_nul_character(db):
    job = enqueue(db, "bad", {})

    def handler(session, payload):
        raise ValueError("a\x00b")

    run_one(db, {"bad": handler})
    assert "\x00" not in job.error
    assert job.error == "ValueError: ab"


@pytest.fixture
def failures(monkeypatch):
    """Record the calls of a hook for the job type "hook"."""
    monkeypatch.setattr(service, "FAILURE_HOOKS", {})
    calls = []
    on_failure("hook", lambda session, payload: calls.append(payload))
    return calls


def _last_attempt(db, kind):
    job = enqueue(db, kind, {"a": 1})
    job.attempts = MAX_ATTEMPTS - 1
    db.flush()
    return job


def test_only_the_last_attempt_calls_the_failure_hook(db, failures):
    first = enqueue(db, "hook", {"a": 0})
    run_one(db, {"hook": _fail})
    assert (first.status, failures) == ("queued", [])
    last = _last_attempt(db, "hook")
    run_one(db, {"hook": _fail})
    assert (last.status, failures) == ("failed", [{"a": 1}])
    _last_attempt(db, "hook")
    run_one(db, {"hook": _ok})
    _last_attempt(db, "other")
    run_one(db, {"other": _fail})
    assert failures == [{"a": 1}]


def test_a_stopped_worker_also_calls_the_failure_hook(db, failures):
    job = _last_attempt(db, "hook")
    job.attempts = MAX_ATTEMPTS
    db.flush()
    run_one(db, {"hook": _ok})
    assert (job.status, job.error) == ("failed", "The worker stopped during the job.")
    assert failures == [{"a": 1}]


def test_an_error_of_the_failure_hook_does_not_change_the_job(db, failures):
    on_failure("hook", lambda session, payload: session.execute(text("SELECT 1 / 0")))
    job = _last_attempt(db, "hook")
    run_one(db, {"hook": _fail})
    assert (job.status, job.error) == ("failed", "RuntimeError: boom")


def _add_and_stop(retry):
    def handler(session, payload):
        session.add(Job(type="kept", payload={}, status="done"))
        raise JobFailed("No result from engine B.", retry=retry)

    return handler


def _kept(db):
    return db.execute(select(Job).where(Job.type == "kept")).scalar_one_or_none() is not None


def test_job_failed_keeps_the_work_and_uses_no_other_attempt(db, failures):
    job = enqueue(db, "hook", {"a": 1})
    run_one(db, {"hook": _add_and_stop(retry=False)})
    assert (job.status, job.attempts, job.error) == ("failed", 1, "No result from engine B.")
    assert _kept(db)
    assert failures == [{"a": 1}]


def test_job_failed_with_retry_keeps_the_work_only_at_the_last_attempt(db):
    job = enqueue(db, "retry", {})
    run_one(db, {"retry": _add_and_stop(retry=True)})
    assert (job.status, job.error) == ("queued", "No result from engine B.")
    assert not _kept(db)
    job.attempts = MAX_ATTEMPTS - 1
    _make_due(db, job)
    run_one(db, {"retry": _add_and_stop(retry=True)})
    assert (job.status, job.error) == ("failed", "No result from engine B.")
    assert _kept(db)


def test_the_ocr_jobs_run_after_all_the_other_jobs(db):
    """Ruling P27: a long book must not delay the embeddings of a release."""
    jobs = [enqueue(db, kind, {}) for kind in ("ocr_page", "ocr_page", "embed_items", "other")]
    order = [2, 4, 1, 3]
    for job, minutes in zip(jobs, order, strict=True):
        # The OCR jobs are the oldest ones. A larger number is an older job.
        age = minutes + (10 if job.type == "ocr_page" else 0)
        job.run_after = func.now() - text(f"interval '{age} minutes'")
    db.flush()
    handlers = {kind: _ok for kind in ("ocr_page", "embed_items", "other")}
    taken = [run_one(db, handlers).id for _ in jobs]
    assert taken == [jobs[3].id, jobs[2].id, jobs[1].id, jobs[0].id]


def test_the_study_jobs_run_after_the_ocr_jobs(db):
    kinds = ("study_section", "write_questions", "ocr_page", "other")
    study, questions, ocr, other = [enqueue(db, kind, {}) for kind in kinds]
    study.run_after = func.now() - text("interval '9 minutes'")
    questions.run_after = func.now() - text("interval '8 minutes'")
    db.flush()
    handlers = {kind: _ok for kind in kinds}
    done = [run_one(db, handlers).id for _ in kinds]
    assert done == [other.id, ocr.id, questions.id, study.id]


def test_a_short_lock_of_a_second_worker_does_not_use_up_an_attempt():
    """A second worker can hold the row for a moment, immediately after the first commit (m165)."""
    own = create_engine(TEST_DATABASE_URL)
    kind = f"moment-test-{uuid.uuid4().hex}"
    calls = []
    try:
        with Session(own) as setup:
            enqueue(setup, kind, {})
            setup.commit()
        with Session(own) as first, Session(own) as second:

            def hold(session):
                second.execute(select(Job).where(Job.type == kind).with_for_update())
                threading.Timer(0.5, second.rollback).start()

            event.listen(first, "after_commit", hold, once=True)
            job = run_one(first, {kind: lambda s, p: calls.append(p)})
            first.commit()
            assert calls == [{}]
            assert (job.status, job.attempts) == ("done", 1)
    finally:
        with Session(own) as cleanup:
            cleanup.execute(delete(Job).where(Job.type == kind))
            cleanup.commit()
        own.dispose()
