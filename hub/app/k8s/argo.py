"""ArgoCD through the Kubernetes API: Applications are CRs, so a refresh is
an annotation and a sync is the `operation` field — no ArgoCD API server, no
ArgoCD credentials, only the operator RBAC (patch on applications)."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable

from sqlalchemy import select

from app.db import session_scope
from app.k8s import ops
from app.models import K8sArgoApp

POLL_INTERVAL_S = 5.0
WAIT_TIMEOUT_S = 600.0
DEFAULT_NAMESPACE = "argocd"

IsAncestor = Callable[[str, str], Awaitable[bool]]


def app_path(namespace: str, name: str) -> str:
    return f"/apis/argoproj.io/v1alpha1/namespaces/{namespace}/applications/{name}"


def _namespace_of(cluster_id: int, name: str) -> str:
    with session_scope() as session:
        row = session.scalar(
            select(K8sArgoApp).where(K8sArgoApp.cluster_id == cluster_id, K8sArgoApp.name == name)
        )
        return row.namespace if row is not None else DEFAULT_NAMESPACE


async def refresh(cluster_id: int, name: str, hard: bool = False) -> None:
    client = ops.client_for(cluster_id)
    try:
        await client.patch(
            app_path(_namespace_of(cluster_id, name), name),
            {
                "metadata": {
                    "annotations": {"argocd.argoproj.io/refresh": "hard" if hard else "normal"}
                }
            },
        )
    finally:
        await client.close()


async def sync(cluster_id: int, name: str, prune: bool = True) -> None:
    client = ops.client_for(cluster_id)
    try:
        path = app_path(_namespace_of(cluster_id, name), name)
        app = await client.get(path)
        revision = app.get("spec", {}).get("source", {}).get("targetRevision") or "HEAD"
        await client.patch(
            path,
            {
                "operation": {
                    "sync": {"prune": prune, "revision": revision},
                    "initiatedBy": {"username": "bifrost"},
                }
            },
        )
    finally:
        await client.close()


def _summary(app: dict) -> tuple[str | None, str | None, str | None, dict]:
    status = app.get("status", {})
    return (
        status.get("sync", {}).get("status"),
        status.get("health", {}).get("status"),
        status.get("sync", {}).get("revision"),
        status.get("operationState") or {},
    )


async def wait_synced(
    cluster_id: int,
    name: str,
    sha: str | None,
    log: Callable[[str], None],
    timeout_s: float = WAIT_TIMEOUT_S,
    is_ancestor: IsAncestor | None = None,
) -> dict:
    """Poll until the Application has synced `sha` (or a descendant) and is
    Healthy. With sha=None: until Synced + Healthy. Degraded once the revision
    is in → failure with the app's conditions and operation message."""
    client = ops.client_for(cluster_id)
    path = app_path(_namespace_of(cluster_id, name), name)
    deadline = time.monotonic() + timeout_s
    last: tuple | None = None
    try:
        while True:
            app = await client.get(path)
            sync_status, health, revision, operation = _summary(app)
            state = (sync_status, health, (revision or "")[:7], operation.get("phase"))
            if state != last:
                log(
                    f"argocd/{name}: sync={sync_status} health={health} "
                    f"revision={(revision or '')[:7]} phase={operation.get('phase') or '-'}\n"
                )
                last = state
            if sha is None:
                reached = sync_status == "Synced"
            elif revision == sha or (revision or "").startswith(sha):
                reached = True
            elif is_ancestor is not None and revision:
                reached = await is_ancestor(sha, revision)
            else:
                reached = False
            if reached and health == "Healthy" and operation.get("phase") not in ("Running",):
                return {"revision": revision, "health": health, "sync": sync_status}
            if reached and health == "Degraded":
                raise RuntimeError(_failure(name, app, operation))
            if operation.get("phase") in ("Failed", "Error") and (
                reached or _operation_after(operation, sha)
            ):
                raise RuntimeError(_failure(name, app, operation))
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"argocd/{name} did not reach {(sha or 'Synced')[:7]} Healthy "
                    f"in {int(timeout_s)}s (sync={sync_status}, health={health})"
                )
            await asyncio.sleep(POLL_INTERVAL_S)
    finally:
        await client.close()


def _operation_after(operation: dict, sha: str | None) -> bool:
    revision = operation.get("syncResult", {}).get("revision") or operation.get(
        "operation", {}
    ).get("sync", {}).get("revision")
    return bool(sha and revision and str(revision).startswith(sha))


def _failure(name: str, app: dict, operation: dict) -> str:
    parts = [f"argocd/{name} is {app.get('status', {}).get('health', {}).get('status')}"]
    if operation.get("message"):
        parts.append(operation["message"])
    for condition in app.get("status", {}).get("conditions", []) or []:
        if condition.get("message"):
            parts.append(f"{condition.get('type')}: {condition['message']}")
    return " — ".join(p for p in parts if p)[:800]


def trim_operation(operation: dict | None) -> dict:
    """The part of status.operationState worth persisting."""
    if not operation:
        return {}
    return {
        "phase": operation.get("phase"),
        "message": operation.get("message"),
        "started_at": operation.get("startedAt"),
        "finished_at": operation.get("finishedAt"),
        "revision": (operation.get("syncResult") or {}).get("revision"),
    }


def dumps(value: object) -> str:
    return json.dumps(value, sort_keys=True)
