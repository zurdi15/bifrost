import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
# The event loop's own pool. Async code (agent ingest, sweeps, the alert and
# delivery engines) opens sessions synchronously on the loop thread; sharing
# the threads' pool meant that once request threads had borrowed every
# connection, the loop blocked pool_timeout seconds per checkout, could not
# send the responses whose dependencies would give connections back, and the
# hub stayed jammed while agents kept reporting.
_loop_engine: Engine | None = None
_loop_session_factory: sessionmaker[Session] | None = None


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record) -> None:  # noqa: ANN001
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _sqlite_engine(path: Path, pool_size: int, max_overflow: int) -> Engine:
    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False},
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=10,
    )
    _configure_sqlite(engine)
    return engine


def init_engine(db_path: Path | None = None) -> Engine:
    global _engine, _session_factory, _loop_engine, _loop_session_factory
    path = db_path or settings.state_db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in (_engine, _loop_engine):
        if old is not None:
            old.dispose()
    # WAL SQLite takes concurrent readers happily; the pool must outsize the
    # control plane's request threads + background tasks or a snapshot storm
    # queues on checkout and everything times out together.
    _engine = _sqlite_engine(path, pool_size=15, max_overflow=25)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    # One thread, sessions that never cross an await: a handful covers the
    # loop's nesting with room to spare.
    _loop_engine = _sqlite_engine(path, pool_size=2, max_overflow=4)
    _loop_session_factory = sessionmaker(bind=_loop_engine, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    assert _engine is not None, "init_engine() must run before get_engine()"
    return _engine


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@contextmanager
def session_scope() -> Iterator[Session]:
    assert _session_factory is not None, "init_engine() must run before session_scope()"
    factory = _loop_session_factory if _on_event_loop() else _session_factory
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session() -> Iterator[Session]:
    """FastAPI dependency: use it through SessionDep."""
    with session_scope() as session:
        yield session


# scope="function": the session commits and gives its connection back when the
# endpoint returns. With FastAPI's default ("request") that happens only after
# the event loop has sent the response, so a stalled loop kept every request's
# connection checked out.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
