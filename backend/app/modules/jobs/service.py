import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, case, func, select, update
from sqlalchemy.orm import Session

from app.modules.jobs.models import Job

log = logging.getLogger(__name__)

# With the waits below, the last attempt is about 3 hours after the first one. A slow computer
# can need this time to load the embedding model.
MAX_ATTEMPTS = 10
RETRY_SECONDS = 30
MAX_RETRY_SECONDS = 3600
ERROR_LIMIT = 2000
# The worker takes a job of these types only if no other job is due. A long book has many of them.
# The last type waits for all the other types.
LOW_PRIORITY = ("ocr_page", "write_questions", "study_section")

Handler = Callable[[Session, dict[str, Any]], None]
FAILURE_HOOKS: dict[str, Handler] = {}


class JobFailed(Exception):
    """The handler cannot complete the job, but the work before this error is good.

    The job gets the status "failed", and the work stays. With retry, the job uses its other
    attempts first. Each of them starts again without the work of the last one.
    """

    def __init__(self, reason: str, *, retry: bool = False) -> None:
        super().__init__(reason)
        self.retry = retry


def on_failure(type: str, hook: Handler) -> None:
    """Call hook with the payload of each job of this type that gets the status "failed".

    The work of the handler is already rolled back, except after JobFailed.
    The hook must accept a duplicate job.
    """
    FAILURE_HOOKS[type] = hook


def _touch(job: Job) -> None:
    job.updated_at = datetime.now(UTC)


def enqueue(session: Session, type: str, payload: dict[str, Any]) -> Job:
    """Add a queued job that can run now. Flush, but do not commit."""
    job = Job(type=type, payload=payload, status="queued", attempts=0, run_after=func.now())
    session.add(job)
    session.flush()
    session.refresh(job)
    return job


def run_now(session: Session, job: Job) -> None:
    """Start a waiting job now, because a person asked for it.

    A worker locks the job that it runs. Skip that job, so that the request does not wait for it.
    """
    free = (
        select(Job.id)
        .where(Job.id == job.id, Job.status == "queued")
        .with_for_update(skip_locked=True)
    )
    session.execute(update(Job).where(Job.id.in_(free)).values(run_after=func.now()))


def _retry_time(attempts: int) -> ColumnElement[datetime]:
    """Give the time of the next attempt. Each wait is two times longer, up to the maximum."""
    seconds = min(RETRY_SECONDS * 2 ** (attempts - 1), MAX_RETRY_SECONDS)
    # now() is the start of the transaction. A slow handler would use up the wait.
    return func.clock_timestamp() + timedelta(seconds=seconds)


def _message(error: Exception) -> str:
    name = "" if isinstance(error, JobFailed) else f"{type(error).__name__}: "
    return f"{name}{error}".replace("\x00", "")[:ERROR_LIMIT]


def _finish(session: Session, job: Job, status: str, error: str | None = None) -> Job:
    job.status = status
    if error is not None:
        job.error = error
    _touch(job)
    session.flush()
    if status == "failed" and job.type in FAILURE_HOOKS:
        try:
            with session.begin_nested():
                FAILURE_HOOKS[job.type](session, job.payload)
        except Exception:
            log.exception("The failure hook of a job failed")
    session.refresh(job)
    return job


def run_one(session: Session, handlers: dict[str, Handler]) -> Job | None:
    """Run one due job. Return the job, or None if no job is due.

    The oldest job is the first one, but the types in LOW_PRIORITY wait for all the other types.

    The function commits the number of the attempt before the handler starts. So an attempt counts
    also if the process stops in the handler. The caller commits the result.
    The handler runs in a savepoint. If it fails, only its own work is rolled back. The error
    JobFailed can keep this work.
    """
    queued = select(Job).where(Job.status == "queued")
    turn = case(
        {kind: number for number, kind in enumerate(LOW_PRIORITY, 1)}, value=Job.type, else_=0
    )
    job = session.execute(
        queued.where(Job.run_after <= func.now())
        .order_by(turn, Job.run_after, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if job is None:
        return None
    handler = handlers.get(job.type)
    if handler is None:
        return _finish(session, job, "failed", "unknown job type")
    if job.attempts >= MAX_ATTEMPTS:
        return _finish(session, job, "failed", "The worker stopped during the job.")

    job.attempts += 1
    # No other worker takes the job before this time. The lock is free for a moment.
    job.run_after = _retry_time(job.attempts)
    _touch(job)
    job_id, attempts = job.id, job.attempts
    session.commit()
    # A different worker can lock the row for a moment while it looks for a job. Wait for it.
    # If this transaction skipped the row, the attempt would count with no run.
    job = session.execute(
        queued.where(Job.id == job_id, Job.attempts == attempts).with_for_update()
    ).scalar_one_or_none()
    if job is None:
        return None
    failed = None
    try:
        with session.begin_nested():
            try:
                handler(session, job.payload)
            except JobFailed as error:
                if error.retry and attempts < MAX_ATTEMPTS:
                    raise
                log.exception("Job %s failed", job_id)
                failed = _message(error)
    except Exception as error:
        log.exception("Job %s failed", job_id)
        job = session.get_one(Job, job_id)
        job.run_after = _retry_time(attempts)
        status = "failed" if attempts >= MAX_ATTEMPTS else "queued"
        return _finish(session, job, status, _message(error))
    status = "done" if failed is None else "failed"
    return _finish(session, session.get_one(Job, job_id), status, failed)
