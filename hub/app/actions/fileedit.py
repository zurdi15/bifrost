"""The config editor's write (docs/control-plane.md, F14): one repo file
replaced wholesale, committed, and deployed the way its owner deploys — the
ArgoCD app whose folder holds it, or the compose project it belongs to."""

import json

from sqlalchemy import select

from app.actions import docker as docker_actions
from app.actions.gitops import (
    _deploy_docker,
    _follow_k8s,
    _gitops,
    _requested_ip,
    _tracked_compose,
)
from app.actions.runner import ActionContext, ActionFailed, ActionSpec
from app.actions.targets import K8S_KINDS, BatchTarget, DockerTarget, K8sTarget, Target
from app.config import settings
from app.db import session_scope
from app.gitops.mapping import same_repo
from app.models import Container, K8sWorkload, Node

MAX_MESSAGE = 200


def owner_target(state, facade, path: str) -> str:  # noqa: ANN001
    """Who deploys `path`: a k8s workload whose app folder holds it, else a
    compose container whose project folder holds it, else nobody."""
    path = path.strip("/")
    mapper = facade.mapper
    if mapper is not None:
        for (kind, name), entries in mapper.index.entries.items():
            if kind not in K8S_KINDS:
                continue
            for entry in entries:
                folder = (entry.get("path") or "").strip("/")
                if path != entry["file"] and not (folder and path.startswith(folder + "/")):
                    continue
                with session_scope() as session:
                    workload = session.scalar(
                        select(K8sWorkload)
                        .where(K8sWorkload.kind == kind, K8sWorkload.name == name)
                        .order_by(K8sWorkload.id)
                    )
                if workload is not None:
                    return f"k8s:{workload.cluster_id}:{kind}:{workload.namespace}:{name}"
    with session_scope() as session:
        rows = session.execute(
            select(Node.uuid, Container.name, Container.compose_json)
            .join(Node, Container.node_id == Node.id)
            .where(Container.compose_json.is_not(None))
            .order_by(Node.name, Container.name)
        ).all()
    best: tuple[int, int, str] | None = None
    for uuid, name, raw in rows:
        compose = json.loads(raw) if raw else None
        if not compose or not same_repo(compose.get("remote", ""), settings.gitops_repo):
            continue
        rel = (compose.get("rel_path") or "").strip("/")
        if rel and not path.startswith(rel + "/"):
            continue
        conn = state.agent_registry.get(uuid)
        live = 1 if conn is not None and docker_actions.CONTROL_CAP in conn.caps else 0
        candidate = (len(rel), live, f"docker:{uuid}:{name}")
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    return best[2] if best else "gitops:file"


def validate(state, target: Target, params: dict) -> None:  # noqa: ANN001
    facade = _gitops()
    path = str(params.get("path") or "").strip("/")
    content = params.get("content")
    if not path:
        raise ValueError("params.path is required")
    if not isinstance(content, str):
        raise ValueError("params.content must be text")
    if "\x00" in content:
        raise ValueError("binary content is not editable here")
    facade.repo.resolve(path)  # inside the clone, or ValueError
    message = params.get("message")
    if message is not None and (not isinstance(message, str) or len(message) > MAX_MESSAGE):
        raise ValueError(f"params.message must be text up to {MAX_MESSAGE} characters")
    if isinstance(target, DockerTarget):
        docker_actions.require_control(state, target.node_uuid)
        _tracked_compose(target)
    elif not isinstance(target, K8sTarget | BatchTarget):
        raise ValueError("file.set targets a service or gitops:file")


async def file_set(ctx: ActionContext) -> dict:
    facade = _gitops()
    path = str(ctx.params["path"]).strip("/")
    content = str(ctx.params["content"])
    message = (ctx.params.get("message") or "").strip() or f"chore: edit {path}"
    sha, changed = await facade.commit(
        kind="file.set",
        target=ctx.target_str,
        message=message,
        edit=lambda repo: {path: content},
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    result: dict = {"commit": sha, "file": path}
    try:
        if isinstance(ctx.target, DockerTarget):
            result["deploy"] = await _deploy_docker(
                ctx, _tracked_compose(ctx.target), pull=True, whole=True
            )
        elif isinstance(ctx.target, K8sTarget):
            followed = await _follow_k8s(ctx, sha)
            if followed:
                result["deploy"] = followed
        else:
            ctx.log("no service owns this file — committed, nothing to deploy\n")
    except Exception as exc:  # noqa: BLE001 — the commit stays, offer the way back
        result["rollback"] = {"commit": sha, "revert_kind": "gitops.revert"}
        raise ActionFailed(str(exc)[:500] or "deploy failed", result) from exc
    return result


def register(runner) -> None:  # noqa: ANN001
    runner.register("gitops.file.set", ActionSpec(run=file_set, validate=validate, timeout_s=900.0))
