"""Docker executors: the agent on the node does the work; the hub only picks
the container and relays the log."""

import json

from sqlalchemy import select

from app.actions.runner import ActionContext, ActionSpec
from app.actions.targets import DockerTarget, Target
from app.db import session_scope
from app.models import Container, Node

KINDS = ("start", "stop", "restart", "pause", "unpause", "kill", "pull")
CONTROL_CAP = "docker.control"


def resolve_container(target: DockerTarget) -> tuple[str, str]:
    """(container_id, image) for the target's current container."""
    with session_scope() as session:
        row = session.execute(
            select(Container.container_id, Container.image)
            .join(Node, Container.node_id == Node.id)
            .where(Node.uuid == target.node_uuid, Container.name == target.name)
        ).first()
    if row is None:
        raise LookupError(f"no container {target.name!r} on node {target.node_uuid}")
    return row[0], row[1] or ""


def require_control(state, node_uuid: str) -> None:  # noqa: ANN001
    conn = state.agent_registry.get(node_uuid)
    if conn is None:
        raise PermissionError("node is offline")
    if CONTROL_CAP not in conn.caps:
        raise PermissionError(
            "the node's agent does not allow control actions (set BIFROST_AGENT_CONTROL=true)"
        )


def validate(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, DockerTarget):
        raise ValueError("docker actions need a docker:<node>:<container> target")
    require_control(state, target.node_uuid)
    resolve_container(target)


def _executor(verb: str):  # noqa: ANN202
    async def run(ctx: ActionContext) -> dict | None:
        assert isinstance(ctx.target, DockerTarget)
        container_id, image = resolve_container(ctx.target)
        params = {"container_id": container_id, "name": ctx.target.name}
        if verb in ("stop", "restart") and ctx.params.get("timeout"):
            params["timeout"] = int(ctx.params["timeout"])
        if verb == "pull":
            params["image"] = ctx.params.get("image") or image
        ctx.log(f"$ docker {verb} {ctx.target.name}\n")
        return await ctx.state.agent_rpc.request(
            ctx.state.agent_registry,
            ctx.target.node_uuid,
            f"a-{ctx.id}",
            f"docker.{verb}",
            params,
            on_log=ctx.log,
            timeout=None,  # the runner's own timeout bounds the whole action
        )

    return run


def register(runner) -> None:  # noqa: ANN001
    for verb in KINDS:
        runner.register(
            f"docker.{verb}",
            ActionSpec(
                run=_executor(verb),
                validate=validate,
                timeout_s=1800.0 if verb == "pull" else 120.0,
            ),
        )


def mask_env(env: list) -> list[dict]:
    """Hide values of env vars that look like credentials; the UI can ask to
    reveal them, but they never leave the hub by default."""
    import re

    secret = re.compile(r"pass|secret|token|key|pwd", re.IGNORECASE)
    out = []
    for entry in env or []:
        if isinstance(entry, str):
            name, _, value = entry.partition("=")
        else:
            name, value = str(entry.get("name", "")), str(entry.get("value", ""))
        masked = bool(secret.search(name)) and value != ""
        out.append({"name": name, "value": "•••" if masked else value, "masked": masked})
    return out


def dump(value: object) -> str:
    return json.dumps(value, sort_keys=True)
