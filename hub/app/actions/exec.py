"""Interactive shells (docs/control-plane.md, F14). The WebSocket handler
opens a session and submits an action; the executor attaches the session to
the agent (docker.exec) or to the API server (pods/exec) and stays alive
until the shell exits. The row is what the timeline keeps — who, where, how
long — never the transcript."""

import asyncio
import contextlib
from dataclasses import dataclass, field

from app.actions import docker as docker_actions
from app.actions.k8s import _require_cluster
from app.actions.runner import ActionContext, ActionSpec
from app.actions.targets import DockerTarget, K8sTarget, Target
from app.k8s import ops

SESSION_TIMEOUT_S = 8 * 3600.0
DEFAULT_CMD = ["/bin/sh"]

# Sessions waiting for, or attached to, an executor — keyed by the token the
# WebSocket handler minted.
sessions: dict[str, "ExecSession"] = {}


@dataclass
class ExecSession:
    token: str
    cmd: list[str]
    cols: int
    rows: int
    pod: str | None = None
    container: str | None = None
    output: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=4096))
    # k8s: the executor drains this into the API server's stdin channel.
    input: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=4096))
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    closed: bool = False
    # docker: where input frames go.
    node_uuid: str | None = None
    rpc_id: str | None = None
    bytes_in: int = 0
    bytes_out: int = 0

    def emit(self, data: bytes) -> None:
        if not data or self.closed:
            return
        self.bytes_out += len(data)
        with contextlib.suppress(asyncio.QueueFull):
            self.output.put_nowait(data)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with contextlib.suppress(asyncio.QueueFull):
            self.output.put_nowait(None)
        with contextlib.suppress(asyncio.QueueFull):
            self.input.put_nowait(None)

    async def send_input(self, state, data: bytes) -> None:  # noqa: ANN001
        if self.closed or not data:
            return
        self.bytes_in += len(data)
        if self.node_uuid and self.rpc_id:
            await state.agent_rpc.input(state.agent_registry, self.node_uuid, self.rpc_id, data)
        else:
            await self.input.put(("data", data))

    async def resize(self, state, cols: int, rows: int) -> None:  # noqa: ANN001
        if self.closed:
            return
        self.cols, self.rows = cols, rows
        if self.node_uuid and self.rpc_id:
            await state.agent_rpc.input(
                state.agent_registry,
                self.node_uuid,
                self.rpc_id,
                resize={"cols": cols, "rows": rows},
            )
        else:
            await self.input.put(("resize", cols, rows))


def _session_of(params: dict) -> ExecSession:
    session = sessions.get(str(params.get("session") or ""))
    if session is None:
        raise LookupError("no terminal session attached to this action")
    return session


def _validate_docker(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, DockerTarget):
        raise ValueError("docker.exec needs a docker target")
    docker_actions.require_control(state, target.node_uuid)
    docker_actions.resolve_container(target)
    _session_of(params)


def _validate_k8s(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, K8sTarget):
        raise ValueError("k8s.exec needs a k8s target")
    _require_cluster(target.cluster_id)
    _session_of(params)


async def run_docker(ctx: ActionContext) -> dict:
    assert isinstance(ctx.target, DockerTarget)
    session = _session_of(ctx.params)
    container_id, _ = docker_actions.resolve_container(ctx.target)
    session.node_uuid = ctx.target.node_uuid
    session.rpc_id = f"a-{ctx.id}"
    session.ready.set()
    try:
        result = await ctx.state.agent_rpc.request(
            ctx.state.agent_registry,
            ctx.target.node_uuid,
            session.rpc_id,
            "docker.exec",
            {
                "container_id": container_id,
                "name": ctx.target.name,
                "cmd": session.cmd,
                "tty": True,
                "cols": session.cols,
                "rows": session.rows,
            },
            on_bytes=session.emit,
            timeout=None,
        )
    finally:
        session.close()
        sessions.pop(session.token, None)
    return {
        "exit_code": (result or {}).get("exit_code", -1),
        "bytes_in": session.bytes_in,
        "bytes_out": session.bytes_out,
    }


async def run_k8s(ctx: ActionContext) -> dict:
    assert isinstance(ctx.target, K8sTarget)
    from app.k8s import exec as k8s_exec

    session = _session_of(ctx.params)
    t = ctx.target
    try:
        pod = session.pod or (
            t.name
            if t.kind == "pod"
            else await ops.first_pod(t.cluster_id, t.kind, t.namespace, t.name)
        )
        if not pod:
            raise LookupError("no pods for this workload")
        exit_code = await k8s_exec.run(t.cluster_id, t.namespace, pod, session)
    finally:
        session.close()
        sessions.pop(session.token, None)
    return {"exit_code": exit_code, "bytes_in": session.bytes_in, "bytes_out": session.bytes_out}


def register(runner) -> None:  # noqa: ANN001
    runner.register(
        "docker.exec",
        ActionSpec(
            run=run_docker, validate=_validate_docker, timeout_s=SESSION_TIMEOUT_S, exclusive=False
        ),
    )
    runner.register(
        "k8s.exec",
        ActionSpec(
            run=run_k8s, validate=_validate_k8s, timeout_s=SESSION_TIMEOUT_S, exclusive=False
        ),
    )
