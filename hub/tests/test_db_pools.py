"""The hub must not jam when request threads borrow every pooled connection.

2026-12-21: after a reconnection storm the threads' pool stayed exhausted for
minutes. The event loop blocked pool_timeout seconds on each synchronous
checkout, so it could not send the responses whose session dependencies would
have handed connections back. These tests pin the two halves of the fix."""

import asyncio
import time

from fastapi.routing import APIRoute, APIWebSocketRoute
from sqlalchemy import text

from app.db import get_engine, get_session, init_engine, session_scope


def test_the_loop_gets_a_connection_while_threads_hold_the_whole_pool(tmp_path):
    init_engine(tmp_path / "bifrost.db")
    engine = get_engine()
    held = []
    try:
        # Every connection the threads' pool will hand out (15 + 25 overflow).
        for _ in range(engine.pool.size() + engine.pool._max_overflow):
            conn = engine.connect()
            conn.execute(text("select 1"))
            held.append(conn)

        async def on_the_loop() -> int:
            with session_scope() as session:
                return session.execute(text("select 1")).scalar_one()

        started = time.monotonic()
        assert asyncio.run(on_the_loop()) == 1
        # Sharing the threads' pool, this waited pool_timeout (10 s) and raised.
        assert time.monotonic() - started < 2
    finally:
        for conn in held:
            conn.close()


def test_threads_and_the_loop_use_different_pools(tmp_path):
    init_engine(tmp_path / "bifrost.db")
    with session_scope() as session:
        thread_bind = session.get_bind()

    async def on_the_loop():
        with session_scope() as session:
            return session.get_bind()

    loop_bind = asyncio.run(on_the_loop())
    assert thread_bind is get_engine()
    assert loop_bind is not thread_bind


def _dependencies(dependant):
    for dep in dependant.dependencies:
        yield dep
        yield from _dependencies(dep)


def _api_routes(routes):
    """Every endpoint, also inside included routers (FastAPI keeps them nested)."""
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from _api_routes(included.routes)
        elif isinstance(route, APIRoute | APIWebSocketRoute):
            yield route


def test_every_endpoint_session_closes_before_the_response(client):
    """FastAPI's default scope runs a yield dependency's exit after the loop
    has sent the response: a stalled loop then holds every request's
    connection. SessionDep sets scope="function"."""
    with_session, offenders = 0, []
    for route in _api_routes(client.app.routes):
        for dep in _dependencies(route.dependant):
            if dep.call is get_session:
                with_session += 1
                if dep.scope != "function":
                    offenders.append(route.path)
    assert offenders == []
    # The guard is looking at something: plenty of endpoints take a session.
    assert with_session > 20


def test_no_session_spans_an_await():
    """On the loop, a session held across an await lets other coroutines
    borrow more connections meanwhile; enough of them drain the loop's small
    pool, and the loop then blocks on it with the holders unable to run."""
    import ast
    from pathlib import Path

    app_dir = Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for path in app_dir.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.With):
                continue
            opens_session = any(
                isinstance(item.context_expr, ast.Call)
                and getattr(item.context_expr.func, "id", None) == "session_scope"
                for item in node.items
            )
            if not opens_session:
                continue
            for stmt in node.body:
                for inner in ast.walk(stmt):
                    if isinstance(inner, ast.Await | ast.AsyncFor | ast.AsyncWith):
                        offenders.append(f"{path.relative_to(app_dir)}:{inner.lineno}")
    assert offenders == []
