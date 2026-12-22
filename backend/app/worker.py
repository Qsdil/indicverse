import logging
import signal
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from types import FrameType
from typing import Any

from sqlalchemy.orm import Session

# SQLAlchemy needs the tables that the foreign keys of the texts use.
import app.modules.register.models  # noqa: F401
from app.db import get_engine
from app.modules.intake.service import run_intake
from app.modules.jobs.service import Handler, run_one
from app.modules.ocr.service import run_ocr
from app.modules.releases.service import verify_all_releases
from app.modules.search.embed import embed_items, get_worker_embedder, load_model

log = logging.getLogger(__name__)

IDLE_SECONDS = 2
VERIFY_SECONDS = 600

SessionFactory = Callable[[], AbstractContextManager[Session]]


def _embed_items(session: Session, payload: dict[str, Any]) -> None:
    load_model()
    embed_items(session, payload, get_worker_embedder())


HANDLERS: dict[str, Handler] = {
    "embed_items": _embed_items,
    "intake_file": run_intake,
    "ocr_page": run_ocr,
}


def session_factory() -> AbstractContextManager[Session]:
    return Session(get_engine())


def tick(factory: SessionFactory, handlers: dict[str, Handler]) -> bool:
    """Run one job in its own session. Commit. Return True if a job ran."""
    with factory() as session:
        job = run_one(session, handlers)
        session.commit()
        return job is not None


def verify_due(factory: SessionFactory, now: float, last: float) -> float:
    """Verify all releases if 600 seconds passed since last. Return the new last time.

    The new time is set before the check, so a failed check does not run again at once.
    """
    if now - last < VERIFY_SECONDS:
        return last
    try:
        with factory() as session:
            failed = verify_all_releases(session)
            session.commit()
    except Exception:
        log.exception("Release verification error")
        return now
    if failed:
        log.error("Releases that failed verification: %s", failed)
    return now


def run_iteration(
    factory: SessionFactory,
    handlers: dict[str, Handler],
    now: float,
    last: float,
    stopping: Callable[[], bool],
) -> tuple[bool, float]:
    """Run one loop step. An error in the job step does not stop the release check."""
    try:
        ran = tick(factory, handlers)
    except Exception:
        log.exception("Worker job error")
        ran = False
    if not stopping():
        last = verify_due(factory, now, last)
    return ran, last


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    stop = False

    def request_stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    last_verify = time.monotonic()
    while not stop:
        ran, last_verify = run_iteration(
            session_factory, HANDLERS, time.monotonic(), last_verify, lambda: stop
        )
        if not ran and not stop:
            time.sleep(IDLE_SECONDS)
    log.info("Worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
