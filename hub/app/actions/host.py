"""Host actions (docs/control-plane.md, F14): reboot and shutdown through the
node's agent. The agent answers before it pulls the plug, but a fast host can
close the socket first — either counts as done."""

import asyncio
import contextlib
import time

from app.actions.runner import ActionContext, ActionSpec
from app.actions.targets import NodeTarget, Target

HOST_CAP = "host.control"
ACK_TIMEOUT_S = 30.0
POLL_S = 0.5


def validate(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, NodeTarget):
        raise ValueError("host actions need a node:<uuid> target")
    conn = state.agent_registry.get(target.node_uuid)
    if conn is None:
        raise PermissionError("node is offline")
    if HOST_CAP not in conn.caps:
        raise PermissionError(
            "the node's agent does not allow host actions (BIFROST_AGENT_HOST_CONTROL=true)"
        )


def _executor(kind: str):  # noqa: ANN202
    async def run(ctx: ActionContext) -> dict:
        assert isinstance(ctx.target, NodeTarget)
        registry = ctx.state.agent_registry
        conn = registry.get(ctx.target.node_uuid)
        if conn is None:
            raise RuntimeError("node is offline")
        ctx.log(f"$ {kind.split('.', 1)[1]} {ctx.target.node_uuid[:8]}\n")
        request = asyncio.create_task(
            ctx.state.agent_rpc.request(
                registry,
                ctx.target.node_uuid,
                f"a-{ctx.id}",
                kind,
                {},
                on_log=ctx.log,
                timeout=ACK_TIMEOUT_S,
            )
        )
        deadline = time.monotonic() + ACK_TIMEOUT_S
        try:
            while True:
                done, _ = await asyncio.wait({request}, timeout=POLL_S)
                if done:
                    result = request.result()
                    return {
                        "acknowledged": True,
                        "socket_closed": not registry.current_is(conn),
                        **(result or {}),
                    }
                if not registry.current_is(conn):
                    # The host went down before the agent could answer —
                    # that is the action working, not failing.
                    ctx.log("agent socket closed — the host is going down\n")
                    return {"acknowledged": False, "socket_closed": True}
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"the agent neither answered nor went away in {int(ACK_TIMEOUT_S)}s"
                    )
        finally:
            if not request.done():
                request.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await request

    return run


def register(runner) -> None:  # noqa: ANN001
    for kind in ("host.reboot", "host.shutdown"):
        runner.register(
            kind, ActionSpec(run=_executor(kind), validate=validate, timeout_s=ACK_TIMEOUT_S + 10)
        )
