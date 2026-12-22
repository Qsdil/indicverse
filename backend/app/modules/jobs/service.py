import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.modules.jobs.models import Job

log = logging.getLogger(__name__)

# With the waits below, the last attempt is about 3 hours after the first one. A slow computer
# can need this time to load the embedding model.
MAX_ATTEMPTS = 10
RETRY_SECONDS = 30
MAX_RETRY_SECONDS = 3600
ERROR_LIMIT = 2000

Handler = Callable[[Session, dict[str, Any]], None]


def _touch(job: Job) -> None:
    job.updated_at = datetime.now(UTC)


def enqueue(session: Session, type: str, payload: dict[str, Any]) -> Job:
    """Add a queued job that can run now. Flush, but do not commit."""
    job = Job(type=type, payload=payload, status="queued", attempts=0, run_after=func.now())
    session.add(job)
    session.flush()
    session.refresh(job)
    return job


def _retry_time(attempts: int) -> ColumnElement[datetime]:
    """Give the time of the next attempt. Each wait is two times longer, up to the maximum."""
    seconds = min(RETRY_SECONDS * 2 ** (attempts - 1), MAX_RETRY_SECONDS)
    # now() is the start of the transaction. A slow handler would use up the wait.
    return func.clock_timestamp() + timedelta(seconds=seconds)


def _finish(session: Session, job: Job, status: str, error: str | None = None) -> Job:
    job.status = status
    if error is not None:
        job.error = error
    _touch(job)
    session.flush()
    session.refresh(job)
    return job


def run_one(session: Session, handlers: dict[str, Handler]) -> Job | None:
    """Run one due job. Return the job, or None if no job is due.

    The function commits the number of the attempt before the handler starts. So an attempt counts
    also if the process stops in the handler. The caller commits the result.
    The handler runs in a savepoint. If it fails, only its own work is rolled back.
    """
    queued = select(Job).where(Job.status == "queued")
    job = session.execute(
        queued.where(Job.run_after <= func.now())
        .order_by(Job.run_after, Job.id)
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
    try:
        with session.begin_nested():
            handler(session, job.payload)
    except Exception as error:
        log.exception("Job %s failed", job_id)
        job = session.get_one(Job, job_id)
        job.run_after = _retry_time(attempts)
        message = f"{type(error).__name__}: {error}".replace("\x00", "")
        status = "failed" if attempts >= MAX_ATTEMPTS else "queued"
        return _finish(session, job, status, message[:ERROR_LIMIT])
    return _finish(session, session.get_one(Job, job_id), "done")
