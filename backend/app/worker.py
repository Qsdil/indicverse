import logging
import signal
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
from types import FrameType
from typing import Any

from sqlalchemy.orm import Session

# SQLAlchemy needs the tables that the foreign keys of the texts use.
import app.modules.register.models  # noqa: F401
from app.db import get_engine
from app.errors import AppError
from app.modules.forge.service import expire_drafts
from app.modules.graph.neo4j_sync import get_driver, sync_outbox
from app.modules.intake.service import run_intake
from app.modules.jobs.service import Handler, JobFailed, run_one
from app.modules.llm.client import get_llm, get_study_llm
from app.modules.ocr.service import run_ocr
from app.modules.questions.service import embed_questions, write_questions
from app.modules.releases.service import verify_all_releases
from app.modules.search.embed import EmbedError, embed_items, get_worker_embedder, load_model
from app.modules.study.service import study_section
from app.modules.testing.runner import run_test_set

log = logging.getLogger(__name__)

IDLE_SECONDS = 2
VERIFY_SECONDS = 600
# The wait after an error of Neo4j.
GRAPH_RETRY_SECONDS = 60
# Without the copy, the worker only deletes the old changes.
GRAPH_OFF_SECONDS = 3600

SessionFactory = Callable[[], AbstractContextManager[Session]]


def _embed_items(session: Session, payload: dict[str, Any]) -> None:
    load_model()
    embed_items(session, payload, get_worker_embedder())


def _run_test_set(session: Session, payload: dict[str, Any]) -> None:
    # The run tells the cases in which the embedding service failed.
    with suppress(EmbedError):
        load_model()
    try:
        run_test_set(
            session,
            payload["name"],
            payload["path"],
            llm=get_llm(),
            embedder=get_worker_embedder(),
        )
    except AppError as error:
        # A repeat cannot correct a wrong name or a wrong path.
        raise JobFailed(error.message) from error


def _study_section(session: Session, payload: dict[str, Any]) -> None:
    # Without the embeddings, the search uses only the words.
    with suppress(EmbedError):
        load_model()
    study_section(session, payload, get_study_llm(), get_worker_embedder())


def _write_questions(session: Session, payload: dict[str, Any]) -> None:
    # Without the embeddings, the handler tries again later.
    with suppress(EmbedError):
        load_model()
    write_questions(session, payload, get_study_llm(), get_worker_embedder())


def _embed_questions(session: Session, payload: dict[str, Any]) -> None:
    load_model()
    embed_questions(session, payload, get_worker_embedder())


HANDLERS: dict[str, Handler] = {
    "embed_items": _embed_items,
    "embed_questions": _embed_questions,
    "intake_file": run_intake,
    "ocr_page": run_ocr,
    "run_test_set": _run_test_set,
    "study_section": _study_section,
    "write_questions": _write_questions,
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


def _expire_drafts(factory: SessionFactory) -> None:
    """Delete the expired drafts. The function does this work only one time each day."""
    try:
        with factory() as session:
            expire_drafts(session)
            session.commit()
    except Exception:
        log.exception("Draft expiry error")


def sync_graph(factory: SessionFactory, now: float, retry_at: float) -> float:
    """Send the changes to the Neo4j copy, if it is on. Return the time of the next try.

    Without the copy, the function only deletes the old changes. An error does not stop the worker.
    """
    if now < retry_at:
        return retry_at
    try:
        driver = get_driver()
        with factory() as session:
            sync_outbox(session, driver)
            session.commit()
    except Exception as error:
        # A message of Neo4j can have the content of an item. So the log has only the type.
        log.warning("The Neo4j copy failed: %s. The changes wait.", type(error).__name__)
        return now + GRAPH_RETRY_SECONDS
    return retry_at if driver is not None else now + GRAPH_OFF_SECONDS


def run_iteration(
    factory: SessionFactory,
    handlers: dict[str, Handler],
    now: float,
    last: float,
    stopping: Callable[[], bool],
) -> tuple[bool, float]:
    """Run one loop step. An error in the job step does not stop the other steps."""
    try:
        ran = tick(factory, handlers)
    except Exception:
        log.exception("Worker job error")
        ran = False
    if not stopping():
        verified = verify_due(factory, now, last)
        if verified != last:
            _expire_drafts(factory)
        last = verified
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
    graph_retry_at = 0.0
    while not stop:
        ran, last_verify = run_iteration(
            session_factory, HANDLERS, time.monotonic(), last_verify, lambda: stop
        )
        if not stop:
            graph_retry_at = sync_graph(session_factory, time.monotonic(), graph_retry_at)
        if not ran and not stop:
            time.sleep(IDLE_SECONDS)
    log.info("Worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
