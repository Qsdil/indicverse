from collections.abc import AsyncIterator, Callable, Iterator
from functools import lru_cache
from typing import Any

import psycopg
from fastapi import Depends, Request
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, ExceptionContext
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for all ORM models."""


def _hide_detail(context: ExceptionContext) -> None:
    """Keep only the first line of a Postgres error. The detail line can have a full row."""
    error = context.original_exception
    if not isinstance(error, psycopg.Error) or error.diag.message_primary is None:
        return
    error.args = (error.diag.message_primary,)
    if context.sqlalchemy_exception is not None:
        name = f"{type(error).__module__}.{type(error).__name__}"
        context.sqlalchemy_exception.args = (f"({name}) {error}",)


def _make_engine(**options: Any) -> Engine:
    # An error text must not show the values of a query. They can be a password hash or a secret.
    engine = create_engine(
        get_settings().database_url, pool_pre_ping=True, hide_parameters=True, **options
    )
    event.listen(engine, "handle_error", _hide_detail)
    return engine


def breaks_constraint(error: IntegrityError, name: str) -> bool:
    """Tell if the error comes from this constraint of the database."""
    return isinstance(error.orig, psycopg.Error) and error.orig.diag.constraint_name == name


@lru_cache
def get_engine() -> Engine:
    """Give the usual engine. Each thread of the api can have one connection."""
    return _make_engine(pool_size=get_settings().api_threads, max_overflow=0)


@lru_cache
def get_counter_engine() -> Engine:
    """Give the engine of the short counter transactions (Ruling R64).

    A request can hold a connection of get_engine while it counts. With one pool, parallel requests
    could hold all the connections and wait for each other. Use this engine only for a transaction
    that needs no other connection.
    """
    return _make_engine(pool_size=5, max_overflow=0)


def if_request_fails(session: Session, undo: Callable[[], None]) -> None:
    """Call undo after the rollback of a request, for a change that is not in the database."""
    session.info.setdefault("undo", []).append(undo)


async def request_slot(request: Request) -> AsyncIterator[None]:
    """Let a request wait until a thread and a connection are free for it (m152).

    A request keeps its connection while it waits for its next thread. Without this limit, all the
    threads can wait for a connection, and the requests with a connection then get no thread.
    FastAPI reads the body before this step, so a slow client does not keep a slot.
    """
    async with request.app.state.request_slots:
        yield


async def quote_slot(request: Request) -> AsyncIterator[None]:
    """Let the public quotes use only some of the slots. A login must not wait for them."""
    async with request.app.state.quote_slots:
        yield


async def ask_slot(request: Request) -> AsyncIterator[None]:
    """Let the slow answers with an LLM use only some of the slots, as in quote_slot."""
    async with request.app.state.ask_slots:
        yield


def get_session(slot: None = Depends(request_slot, scope="function")) -> Iterator[Session]:
    """Give one Session for one request. Commit on success, roll back on error."""
    with Session(get_engine()) as session:
        try:
            yield session
        except Exception:
            try:
                session.rollback()
            finally:
                for undo in session.info.pop("undo", []):
                    undo()
            raise
        # Do not call undo if the commit fails. The database possibly has the change.
        session.commit()


# With the scope "function", the commit is before the answer. With the default scope, it is
# after the answer: the next request of the client can then read old data.
DB_SESSION = Depends(get_session, scope="function")
