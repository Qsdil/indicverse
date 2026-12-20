from collections.abc import Iterator
from functools import lru_cache

from fastapi import Depends
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for all ORM models."""


@lru_cache
def get_engine() -> Engine:
    # An error text must not show the values of a query. They can be a password hash or a secret.
    return create_engine(get_settings().database_url, pool_pre_ping=True, hide_parameters=True)


@lru_cache
def get_counter_engine() -> Engine:
    """Give the engine of the short counter transactions (Ruling R64).

    A request can hold a connection of get_engine while it counts. With one pool, parallel requests
    could hold all the connections and wait for each other. Use this engine only for a transaction
    that needs no other connection.
    """
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        hide_parameters=True,
        pool_size=5,
        max_overflow=0,
    )


def get_session() -> Iterator[Session]:
    """Give one Session for one request. Commit on success, roll back on error."""
    with Session(get_engine()) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


# With the scope "function", the commit is before the answer. With the default scope, it is
# after the answer: the next request of the client can then read old data.
DB_SESSION = Depends(get_session, scope="function")
