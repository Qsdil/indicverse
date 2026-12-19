import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.modules.jobs.models import Job

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
RETRY_SECONDS = 30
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


def run_one(session: Session, handlers: dict[str, Handler]) -> Job | None:
    """Run one due job. Return the job, or None if no job is due.

    The handler runs in a savepoint. If it fails, only its own work is rolled back.
    """
    job = session.execute(
        select(Job)
        .where(Job.status == "queued", Job.run_after <= func.now())
        .order_by(Job.run_after, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if job is None:
        return None

    handler = handlers.get(job.type)
    if handler is None:
        job.status = "failed"
        job.error = "unknown job type"
        _touch(job)
        session.flush()
        return job

    job.status = "running"
    _touch(job)
    session.flush()
    job_id, payload = job.id, job.payload
    try:
        with session.begin_nested():
            handler(session, payload)
    except Exception as error:
        log.exception("Job %s failed", job_id)
        job = session.get_one(Job, job_id)
        job.attempts += 1
        message = f"{type(error).__name__}: {error}".replace("\x00", "")
        job.error = message[:ERROR_LIMIT]
        if job.attempts >= MAX_ATTEMPTS:
            job.status = "failed"
        else:
            job.status = "queued"
            # now() is the start of the transaction. A slow handler would use up the wait.
            job.run_after = func.clock_timestamp() + text(
                f"interval '{RETRY_SECONDS * job.attempts} seconds'"
            )
    else:
        job = session.get_one(Job, job_id)
        job.status = "done"
    _touch(job)
    session.flush()
    session.refresh(job)
    return job
