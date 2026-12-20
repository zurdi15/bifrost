"""Control-plane API: submit and follow actions, live inspect/describe."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.actions import docker as docker_actions
from app.actions.runner import ActionRunner, serialize_action
from app.actions.targets import DockerTarget, K8sTarget, parse_target
from app.auth.deps import Actor, client_ip, require_operate, stamp
from app.db import get_session
from app.k8s import ops
from app.models import Action

router = APIRouter()

INSPECT_TIMEOUT_S = 15.0


def _runner(request: Request) -> ActionRunner:
    return request.app.state.actions


class ActionCreate(BaseModel):
    kind: str
    target: str
    params: dict = {}


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, TimeoutError):
        return HTTPException(status_code=504, detail="the agent did not answer in time")
    return HTTPException(status_code=502, detail=str(exc)[:300])


@router.post("/actions", status_code=202)
def create_action(
    body: ActionCreate, request: Request, actor: Actor = Depends(require_operate)
) -> dict:
    try:
        return _runner(request).submit(
            body.kind,
            body.target,
            stamp(body.params, actor),
            client_ip(request),
        )
    except (ValueError, LookupError, PermissionError) as exc:
        raise _http_error(exc) from exc


@router.get("/actions")
def list_actions(
    request: Request,
    session: Session = Depends(get_session),
    target: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict]:
    stmt = select(Action).order_by(Action.id.desc()).limit(min(max(limit, 1), 500))
    if target is not None:
        stmt = stmt.where(Action.target == target)
    if kind is not None:
        stmt = stmt.where(Action.kind == kind)
    if status is not None:
        stmt = stmt.where(Action.status == status)
    runner = _runner(request)
    out = []
    for action in session.scalars(stmt):
        live = runner.live_log(action.id)
        out.append(serialize_action(action, len(live) if live is not None else None))
    return out


def _get_action(session: Session, action_id: int) -> Action:
    action = session.get(Action, action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="action not found")
    return action


@router.get("/actions/{action_id}")
def get_action(action_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    action = _get_action(session, action_id)
    live = _runner(request).live_log(action.id)
    return serialize_action(action, len(live) if live is not None else None)


@router.get("/actions/{action_id}/log", response_class=PlainTextResponse)
def get_action_log(
    action_id: int, request: Request, session: Session = Depends(get_session)
) -> str:
    action = _get_action(session, action_id)
    live = _runner(request).live_log(action.id)
    return live if live is not None else (action.log or "")


@router.post(
    "/actions/{action_id}/cancel", status_code=202, dependencies=[Depends(require_operate)]
)
async def cancel_action(action_id: int, request: Request) -> dict:
    cancelled = await _runner(request).cancel(action_id)
    if not cancelled:
        raise HTTPException(status_code=409, detail="action is not running")
    return {"id": action_id, "cancelling": True}


@router.get("/inspect", dependencies=[Depends(require_operate)])
async def inspect(target: str, request: Request) -> dict:
    """Live detail for a service: docker inspect through the agent, or the
    k8s describe (pods, container states, Warning events)."""
    state = request.app.state
    try:
        parsed = parse_target(target)
        if isinstance(parsed, DockerTarget):
            docker_actions.require_control(state, parsed.node_uuid)
            container_id, _ = docker_actions.resolve_container(parsed)
            rpc = state.agent_rpc
            result = await rpc.request(
                state.agent_registry,
                parsed.node_uuid,
                rpc.stream_id(),
                "docker.inspect",
                {"container_id": container_id, "name": parsed.name},
                timeout=INSPECT_TIMEOUT_S,
            )
            result = dict(result)
            result["env"] = docker_actions.mask_env(result.get("env") or [])
            return {"source": "docker", "target": target, **result}
        if isinstance(parsed, K8sTarget):
            described = await asyncio.wait_for(
                ops.describe(parsed.cluster_id, parsed.kind, parsed.namespace, parsed.name),
                INSPECT_TIMEOUT_S,
            )
            return {"source": "k8s", "target": target, **described}
        raise ValueError("inspect applies to docker and k8s targets")
    except (ValueError, LookupError, PermissionError, TimeoutError, RuntimeError) as exc:
        raise _http_error(exc) from exc
