"""Per-cluster inventory sync.

One asyncio task per enabled cluster polls the API every SYNC_INTERVAL_S and
reconciles the inventory tables. Polling (instead of streaming watches) keeps
the client trivial and is plenty for a homelab; a resourceVersion-resuming
watch is a documented roadmap optimization.
"""

import asyncio
import contextlib
import dataclasses
import json
import logging
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import delete, select

from app.bus import EventBus
from app.config import settings
from app.db import session_scope
from app.k8s import deploys, mapper
from app.k8s.client import K8sClient
from app.k8s.discovery import resolve_node_name
from app.models import (
    K8sArgoApp,
    K8sCluster,
    K8sCronJob,
    K8sIngress,
    K8sJobRun,
    K8sPod,
    K8sService,
    K8sWorkload,
    Node,
    now_ts,
)

logger = logging.getLogger("bifrost.k8s")

SYNC_INTERVAL_S = 30
JOB_RUNS_KEPT_PER_CRONJOB = 50
# No successful sync for this long and the inventory is a snapshot from
# before the outage: cards degrade to "unknown" instead of reporting the last
# replica counts as live health.
STALE_AFTER_S = 4 * SYNC_INTERVAL_S
PROBE_TIMEOUT_S = 2.0


def is_stale(cluster: K8sCluster) -> bool:
    return cluster.last_sync is None or now_ts() - cluster.last_sync > STALE_AFTER_S


def is_connect_error(exc: BaseException) -> bool:
    return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, OSError))


async def _reachable(host: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), PROBE_TIMEOUT_S)
    except (OSError, TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    return True


async def heal_api_url(cluster_id: int) -> str | None:
    """A discovered cluster whose api_url stopped connecting: re-resolve the
    node name and probe the other known candidates, switching to the first
    that answers on the API port. Returns the new URL, None when nothing else
    is reachable (or the cluster was configured by hand)."""
    with session_scope() as session:
        cluster = session.get(K8sCluster, cluster_id)
        if cluster is None or cluster.source != "discovered" or not cluster.api_url:
            return None
        node = (
            session.get(Node, cluster.discovered_node_id)
            if cluster.discovered_node_id is not None
            else None
        )
        node_name = node.name if node is not None else None
        stored = json.loads(cluster.api_candidates_json or "[]")
        current = cluster.api_url
    parts = urlsplit(current)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    fresh = resolve_node_name(node_name) if node_name else None
    for host in dict.fromkeys(a for a in (fresh, *stored) if a):
        if host == parts.hostname or not await _reachable(host, port):
            continue
        netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        new_url = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        with session_scope() as session:
            cluster = session.get(K8sCluster, cluster_id)
            if cluster is not None:
                cluster.api_url = new_url
        logger.info(
            "cluster %s: API unreachable at %s, switched to %s", cluster_id, parts.hostname, host
        )
        return new_url
    return None


WORKLOAD_PATHS = {
    "deployment": "/apis/apps/v1/deployments",
    "daemonset": "/apis/apps/v1/daemonsets",
    "statefulset": "/apis/apps/v1/statefulsets",
}


def _sync_table(
    session,
    model,
    cluster_id: int,
    rows: list[dict],
    keys: tuple[str, ...],  # noqa: ANN001
) -> bool:
    """Reconcile one inventory table. Returns whether anything changed, so the
    caller can tell the UI without spamming an event every sync cycle."""
    existing = {
        tuple(getattr(row, k) for k in keys): row
        for row in session.scalars(select(model).where(model.cluster_id == cluster_id))
    }
    seen = set()
    ts = now_ts()
    changed = False
    for data in rows:
        key = tuple(data[k] for k in keys)
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = model(cluster_id=cluster_id)
            session.add(row)
            changed = True
        for field, value in data.items():
            if getattr(row, field, None) != value:
                setattr(row, field, value)
                changed = True
        if hasattr(row, "updated_at"):
            row.updated_at = ts
    for key, row in existing.items():
        if key not in seen:
            session.delete(row)
            changed = True
    return changed


@dataclass
class Trackers:
    """What the sync hands its before/after state to (docs/notifications.md)."""

    deploy: deploys.DeployTracker = dataclasses.field(default_factory=deploys.DeployTracker)
    health: deploys.WorkloadHealthTracker = dataclasses.field(
        default_factory=deploys.WorkloadHealthTracker
    )


async def sync_cluster_once(
    cluster_id: int, client: K8sClient, bus: EventBus, trackers: Trackers | None = None
) -> None:
    """One full inventory pull + reconcile. Raises on API errors."""
    workloads = []
    for kind, path in WORKLOAD_PATHS.items():
        for obj in await client.list_items(path):
            workloads.append(mapper.map_workload(kind, obj))
    pods = [mapper.map_pod(o) for o in await client.list_items("/api/v1/pods")]
    for pod in pods:
        pod["container_states_json"] = json.dumps(pod.pop("container_states", []))

    # Live usage via metrics-server; clusters without it just skip stats.
    pod_usage: dict[tuple[str, str], tuple[int, int]] = {}
    try:
        for obj in await client.list_items("/apis/metrics.k8s.io/v1beta1/pods"):
            namespace, name, cpu, mem = mapper.map_pod_metrics(obj)
            pod_usage[(namespace, name)] = (cpu, mem)
    except Exception:  # noqa: BLE001 — 404/403 without metrics-server
        pod_usage = {}
    workload_usage: dict[tuple[str, str, str], list[int]] = {}
    for pod in pods:
        target = mapper.workload_of_pod(pod)
        usage = pod_usage.get((pod["namespace"], pod["name"]))
        if target is None or usage is None:
            continue
        totals = workload_usage.setdefault(target, [0, 0])
        totals[0] += usage[0]
        totals[1] += usage[1]
    for workload in workloads:
        totals = workload_usage.get((workload["kind"], workload["namespace"], workload["name"]))
        workload["cpu_millis"] = totals[0] if totals else None
        workload["mem_bytes"] = totals[1] if totals else None
    services = [mapper.map_service(o) for o in await client.list_items("/api/v1/services")]
    ingresses = [
        mapper.map_ingress(o)
        for o in await client.list_items("/apis/networking.k8s.io/v1/ingresses")
    ]
    cronjobs = [mapper.map_cronjob(o) for o in await client.list_items("/apis/batch/v1/cronjobs")]
    job_runs = [
        run
        for o in await client.list_items("/apis/batch/v1/jobs")
        if (run := mapper.map_job_run(o)) is not None
    ]
    # ArgoCD Applications, when the cluster has ArgoCD (and the token may
    # read them); anything else is "no GitOps view", not an error.
    argo_apps: list[dict] | None
    try:
        argo_apps = [
            mapper.map_argo_app(o)
            for o in await client.list_items("/apis/argoproj.io/v1alpha1/applications")
        ]
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in (403, 404):
            raise
        argo_apps = None

    new_runs: list[dict] = []
    inventory_changed = False
    with session_scope() as session:
        # Plain copies of the state before the reconcile: rows are mutated in
        # place by _sync_table, and deploy detection diffs before vs after.
        argo_before = {
            row.name: deploys.ArgoState.of(
                {
                    "name": row.name,
                    "namespace": row.namespace,
                    "sync_status": row.sync_status,
                    "health_status": row.health_status,
                    "revision": row.revision,
                    "operation_json": row.operation_json,
                    "resources_json": row.resources_json,
                }
            )
            for row in session.scalars(
                select(K8sArgoApp).where(K8sArgoApp.cluster_id == cluster_id)
            )
        }
        images_before = deploys.images_of(
            [
                {
                    "kind": w.kind,
                    "namespace": w.namespace,
                    "name": w.name,
                    "images_json": w.images_json,
                }
                for w in session.scalars(
                    select(K8sWorkload).where(K8sWorkload.cluster_id == cluster_id)
                )
            ]
        )
        for model, rows, keys in (
            (K8sWorkload, workloads, ("kind", "namespace", "name")),
            (K8sPod, pods, ("namespace", "name")),
            (K8sService, services, ("namespace", "name")),
            (K8sIngress, ingresses, ("namespace", "name")),
            (K8sCronJob, cronjobs, ("namespace", "name")),
        ):
            if _sync_table(session, model, cluster_id, rows, keys):
                inventory_changed = True
        argo_changed = argo_apps is not None and _sync_table(
            session, K8sArgoApp, cluster_id, argo_apps, ("name",)
        )
        session.flush()

        cronjob_rows = {
            (c.namespace, c.name): c
            for c in session.scalars(select(K8sCronJob).where(K8sCronJob.cluster_id == cluster_id))
        }
        for run in job_runs:
            cronjob = cronjob_rows.get((run["namespace"], run["cronjob_name"]))
            if cronjob is None:
                continue
            exists = session.scalar(
                select(K8sJobRun).where(
                    K8sJobRun.cronjob_id == cronjob.id,
                    K8sJobRun.job_name == run["job_name"],
                )
            )
            if exists is not None:
                continue
            session.add(
                K8sJobRun(
                    cronjob_id=cronjob.id,
                    job_name=run["job_name"],
                    started_ts=run["started_ts"],
                    finished_ts=run["finished_ts"],
                    succeeded=run["succeeded"],
                    duration_s=run["duration_s"],
                    failure_reason=run["failure_reason"],
                )
            )
            cronjob.last_result = "ok" if run["succeeded"] else "failed"
            cronjob.last_duration_s = run["duration_s"]
            # last_run_ts stays owned by the mapper (lastScheduleTime):
            # writing finished_ts here made every following sync flip it
            # back and look like an inventory change.
            new_runs.append(
                {
                    "cluster_id": cluster_id,
                    "namespace": run["namespace"],
                    "cronjob": run["cronjob_name"],
                    "job_name": run["job_name"],
                    "succeeded": run["succeeded"],
                    "duration_s": run["duration_s"],
                    "failure_reason": run["failure_reason"],
                }
            )

        # Bound per-cronjob history.
        for cronjob in cronjob_rows.values():
            stale_ids = [
                r.id
                for r in session.scalars(
                    select(K8sJobRun)
                    .where(K8sJobRun.cronjob_id == cronjob.id)
                    .order_by(K8sJobRun.finished_ts.desc())
                ).all()[JOB_RUNS_KEPT_PER_CRONJOB:]
            ]
            if stale_ids:
                session.execute(delete(K8sJobRun).where(K8sJobRun.id.in_(stale_ids)))

        cluster = session.get(K8sCluster, cluster_id)
        recovered = False
        if cluster is not None:
            # First good sync after an outage: the UI holds cards flagged
            # stale, so it must refresh even if nothing in the inventory moved.
            recovered = cluster.status != "ok"
            cluster.status = "ok"
            cluster.last_sync = now_ts()

    tracked: list[tuple[str, dict]] = []
    if trackers is not None:
        reasons = deploys.workload_reasons(pods)
        try:
            if argo_apps is not None:
                tracked += trackers.deploy.observe(
                    cluster_id,
                    argo_before,
                    {a["name"]: deploys.ArgoState.of(a) for a in argo_apps},
                    images_before,
                    deploys.images_of(workloads),
                    now_ts(),
                    reasons,
                )
            tracked += trackers.health.observe(cluster_id, workloads, reasons)
            await deploys.annotate(tracked)
        except Exception:
            # Detection is a bonus on top of the inventory: never fail a sync.
            logger.exception("cluster %s: deploy/health tracking failed", cluster_id)

    if inventory_changed or recovered:
        bus.publish("k8s.synced", {"cluster_id": cluster_id})
    if argo_changed:
        bus.publish("k8s.argo.updated", {"cluster_id": cluster_id})
    for run in new_runs:
        bus.publish("k8s.cronjob.run", run)
    for topic, data in tracked:
        bus.publish(topic, data)


class K8sManager:
    """Owns one sync loop per enabled cluster; refresh() reconciles tasks
    after cluster CRUD or discovery."""

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._tasks: dict[int, asyncio.Task] = {}
        # Clusters already announced as stale: one k8s.stale per outage.
        self._stale: set[int] = set()
        self.trackers = Trackers()
        # The loop the manager runs on; request_refresh() hops onto it from
        # request-handler threads. (Not `_loop`: that is the per-cluster task.)
        self._event_loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        self._event_loop = asyncio.get_running_loop()
        await self.refresh()

    async def refresh(self) -> None:
        with session_scope() as session:
            enabled_ids = set(
                session.scalars(select(K8sCluster.id).where(K8sCluster.enabled.is_(True))).all()
            )
        # A finished task is as good as gone: a loop that somehow exited (a
        # crash its own guard could not catch) must be recreated, not left in
        # the dict freezing the cluster's cards until a hub restart.
        for cluster_id, task in list(self._tasks.items()):
            if task.done():
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    task.result()  # drain the exception so it is not "never retrieved"
                del self._tasks[cluster_id]
        for cluster_id in enabled_ids - self._tasks.keys():
            self._tasks[cluster_id] = asyncio.create_task(
                self._loop(cluster_id), name=f"k8s-sync-{cluster_id}"
            )
        for cluster_id in list(self._tasks.keys() - enabled_ids):
            self._tasks.pop(cluster_id).cancel()

    def request_refresh(self) -> None:
        """Reconcile soon. Called from sync request handlers, which FastAPI
        runs in a worker thread with no event loop of its own — so hand the
        task to the loop the manager started on, thread-safely."""
        loop = self._event_loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(lambda: loop.create_task(self.refresh()))

    async def stop(self) -> None:
        # Snapshot and clear first: a refresh() racing us (its prune deletes
        # done tasks) must not mutate the dict mid-iteration.
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _loop(self, cluster_id: int) -> None:
        # The loop must outlive anything a single cycle can raise: a cycle
        # that dies (its own error handler failing under an exhausted pool,
        # say) once froze this cluster's cards until a hub restart.
        while True:
            healed = False
            try:
                healed = await self._sync_cycle(cluster_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("cluster %s sync cycle crashed", cluster_id)
            if healed:
                continue  # retry right away on the address that answered
            await asyncio.sleep(SYNC_INTERVAL_S)

    async def _sync_cycle(self, cluster_id: int) -> bool:
        """One inventory pull. Returns True when the API address self-healed
        and the next attempt should run immediately."""
        client: K8sClient | None = None
        try:
            with session_scope() as session:
                cluster = session.get(K8sCluster, cluster_id)
                if cluster is None:
                    return False
                client = K8sClient.from_cluster(
                    cluster, cert_dir=settings.data_dir / "k8s" / str(cluster_id)
                )
            await sync_cluster_once(cluster_id, client, self._bus, self.trackers)
            if cluster_id in self._stale:
                self._stale.discard(cluster_id)
                self._bus.publish("k8s.recovered", {"cluster_id": cluster_id})
            return False
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("cluster %s sync failed: %s", cluster_id, exc)
            self._mark_stale(cluster_id, exc)
            if is_connect_error(exc):
                return await heal_api_url(cluster_id) is not None
            return False
        finally:
            if client is not None:
                await client.close()

    def _mark_stale(self, cluster_id: int, exc: Exception) -> None:
        """Record the failure and announce the cluster stale — best effort:
        the very condition that failed the sync (an exhausted pool) can fail
        this write too, and it must never take the loop down with it."""
        error = f"error: {str(exc)[:200]}"
        stale = True  # assume stale if we cannot even read the row
        name: str | None = None
        try:
            with session_scope() as session:
                cluster = session.get(K8sCluster, cluster_id)
                if cluster is not None:
                    cluster.status = error
                    stale = is_stale(cluster)
                    name = cluster.name
        except Exception:
            logger.debug("could not record sync error for cluster %s", cluster_id)
        if stale and cluster_id not in self._stale:
            self._stale.add(cluster_id)
            payload: dict = {"cluster_id": cluster_id, "error": error}
            if name:
                payload["cluster"] = name
            self._bus.publish("k8s.stale", payload)
