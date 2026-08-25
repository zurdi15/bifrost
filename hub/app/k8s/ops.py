"""Ephemeral Kubernetes writes (docs/control-plane.md): the operations that do
not diverge from Git and therefore survive ArgoCD's selfHeal — pod deletion,
Jobs spawned from CronJobs, log and event reads. Nothing here touches a
workload's spec."""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable

import httpx

from app.config import settings
from app.db import session_scope
from app.k8s.client import K8sClient
from app.k8s.mapper import map_container_states
from app.models import K8sCluster

POLL_INTERVAL_S = 2.0
RESTART_TIMEOUT_S = 300.0
DESCRIBE_EVENTS = 20

WORKLOAD_PATHS = {
    "deployment": "/apis/apps/v1/namespaces/{ns}/deployments/{name}",
    "statefulset": "/apis/apps/v1/namespaces/{ns}/statefulsets/{name}",
    "daemonset": "/apis/apps/v1/namespaces/{ns}/daemonsets/{name}",
    "cronjob": "/apis/batch/v1/namespaces/{ns}/cronjobs/{name}",
    "pod": "/api/v1/namespaces/{ns}/pods/{name}",
}

# Injectable for tests.
transport: httpx.AsyncBaseTransport | None = None


def client_for(cluster_id: int) -> K8sClient:
    with session_scope() as session:
        cluster = session.get(K8sCluster, cluster_id)
        if cluster is None:
            raise LookupError(f"cluster {cluster_id} not found")
        return K8sClient.from_cluster(
            cluster, cert_dir=settings.data_dir / "k8s" / str(cluster_id), transport=transport
        )


def _selector(obj: dict) -> str:
    labels = obj.get("spec", {}).get("selector", {}).get("matchLabels", {})
    if not labels:
        raise ValueError("workload has no matchLabels selector")
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items()))


def _ready(kind: str, obj: dict) -> tuple[int, int]:
    """(ready, desired) for a workload object."""
    status, spec = obj.get("status", {}), obj.get("spec", {})
    if kind == "daemonset":
        return status.get("numberReady", 0), status.get("desiredNumberScheduled", 0)
    return status.get("readyReplicas", 0) or 0, spec.get("replicas", 1) or 0


async def _pods_of(client: K8sClient, ns: str, selector: str) -> list[dict]:
    return await client.list_items(
        f"/api/v1/namespaces/{ns}/pods", params={"labelSelector": selector}
    )


async def delete_pod(cluster_id: int, ns: str, name: str) -> None:
    client = client_for(cluster_id)
    try:
        await client.delete(f"/api/v1/namespaces/{ns}/pods/{name}")
    finally:
        await client.close()


async def rolling_restart(
    cluster_id: int, kind: str, ns: str, name: str, log: Callable[[str], None]
) -> dict:
    """Delete the workload's pods one at a time, waiting for the controller to
    bring the replica count back between deletions. Nothing in the spec
    changes, so ArgoCD sees no drift."""
    if kind not in ("deployment", "statefulset", "daemonset"):
        raise ValueError(f"cannot restart a {kind}")
    client = client_for(cluster_id)
    deadline = time.monotonic() + RESTART_TIMEOUT_S
    path = WORKLOAD_PATHS[kind].format(ns=ns, name=name)
    try:
        workload = await client.get(path)
        selector = _selector(workload)
        pods = [p["metadata"]["name"] for p in await _pods_of(client, ns, selector)]
        ready, desired = _ready(kind, workload)
        log(f"{kind}/{name}: {len(pods)} pod(s), {ready}/{desired} ready\n")
        for pod in pods:
            log(f"deleting pod {pod}\n")
            await client.delete(f"/api/v1/namespaces/{ns}/pods/{pod}")
            await asyncio.sleep(POLL_INTERVAL_S)
            while True:
                workload = await client.get(path)
                ready, desired = _ready(kind, workload)
                live = {p["metadata"]["name"] for p in await _pods_of(client, ns, selector)}
                if ready >= desired and pod not in live:
                    log(f"{ready}/{desired} ready\n")
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError(f"{kind}/{name} not ready after {int(RESTART_TIMEOUT_S)}s")
                await asyncio.sleep(POLL_INTERVAL_S)
        return {"pods": pods, "ready": ready, "desired": desired}
    finally:
        await client.close()


async def run_cronjob(cluster_id: int, ns: str, name: str) -> str:
    """Create a Job from the CronJob's template, owned by it so the watcher
    records the run like a scheduled one."""
    client = client_for(cluster_id)
    try:
        cronjob = await client.get(WORKLOAD_PATHS["cronjob"].format(ns=ns, name=name))
        template = cronjob.get("spec", {}).get("jobTemplate", {})
        job_name = f"{name}-manual-{int(time.time())}"
        meta = dict(template.get("metadata", {}))
        labels = dict(meta.get("labels", {}))
        labels["bifrost.io/manual"] = "true"
        annotations = dict(meta.get("annotations", {}))
        annotations["cronjob.kubernetes.io/instantiate"] = "manual"
        job = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": job_name,
                "namespace": ns,
                "labels": labels,
                "annotations": annotations,
                "ownerReferences": [
                    {
                        "apiVersion": "batch/v1",
                        "kind": "CronJob",
                        "name": name,
                        "uid": cronjob.get("metadata", {}).get("uid", ""),
                        "controller": True,
                        "blockOwnerDeletion": True,
                    }
                ],
            },
            "spec": template.get("spec", {}),
        }
        await client.post(f"/apis/batch/v1/namespaces/{ns}/jobs", job)
        return job_name
    finally:
        await client.close()


def _pod_summary(pod: dict) -> dict:
    meta, status = pod.get("metadata", {}), pod.get("status", {})
    states = map_container_states(status)
    return {
        "name": meta.get("name", ""),
        "phase": status.get("phase"),
        "ready": bool(states) and all(c["ready"] for c in states),
        "restarts": sum(c["restarts"] for c in states),
        "node_name": pod.get("spec", {}).get("nodeName"),
        "containers": states,
    }


async def _workload_pods(client: K8sClient, kind: str, ns: str, name: str) -> list[dict]:
    if kind == "pod":
        return [await client.get(WORKLOAD_PATHS["pod"].format(ns=ns, name=name))]
    if kind == "cronjob":
        return await _pods_of(client, ns, "job-name")  # label presence: any Job's pods
    workload = await client.get(WORKLOAD_PATHS[kind].format(ns=ns, name=name))
    return await _pods_of(client, ns, _selector(workload))


async def describe(cluster_id: int, kind: str, ns: str, name: str) -> dict:
    """Pods with container states plus the recent Warning events that belong
    to the workload or its pods — what `kubectl describe` would tell you."""
    client = client_for(cluster_id)
    try:
        if kind == "cronjob":
            pods_raw: list[dict] = []
        else:
            pods_raw = await _workload_pods(client, kind, ns, name)
        pods = [_pod_summary(p) for p in pods_raw]
        related = {name} | {p["name"] for p in pods}
        related |= {
            o.get("name", "")
            for p in pods_raw
            for o in p.get("metadata", {}).get("ownerReferences", [])
        }
        events = []
        for ev in await client.list_items(
            f"/api/v1/namespaces/{ns}/events", params={"fieldSelector": "type=Warning"}
        ):
            obj = ev.get("involvedObject", {})
            if obj.get("name") not in related:
                continue
            events.append(
                {
                    "ts": (
                        ev.get("lastTimestamp") or ev.get("eventTime") or ev.get("firstTimestamp")
                    ),
                    "type": ev.get("type"),
                    "reason": ev.get("reason"),
                    "message": ev.get("message"),
                    "object": f"{obj.get('kind', '')}/{obj.get('name', '')}",
                    "count": ev.get("count", 1),
                }
            )
        events.sort(key=lambda e: e["ts"] or "")
        return {"pods": pods, "events": events[-DESCRIBE_EVENTS:]}
    finally:
        await client.close()


async def first_pod(cluster_id: int, kind: str, ns: str, name: str) -> str | None:
    client = client_for(cluster_id)
    try:
        pods = await _workload_pods(client, kind, ns, name)
    finally:
        await client.close()
    return pods[0]["metadata"]["name"] if pods else None


async def log_lines(
    cluster_id: int,
    ns: str,
    pod: str,
    container: str | None = None,
    tail: int = 200,
    previous: bool = False,
    follow: bool = False,
) -> AsyncIterator[str]:
    client = client_for(cluster_id)
    params: dict = {"tailLines": tail, "timestamps": "false"}
    if container:
        params["container"] = container
    if previous:
        params["previous"] = "true"
    if follow:
        params["follow"] = "true"
    try:
        async for line in client.stream(f"/api/v1/namespaces/{ns}/pods/{pod}/log", params):
            yield line
    finally:
        with contextlib.suppress(Exception):
            await client.close()
