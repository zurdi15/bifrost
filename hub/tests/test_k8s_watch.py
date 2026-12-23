"""The informer and the loop around it, against an API server that streams."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest

from app.bus import EventBus
from app.db import session_scope
from app.k8s import informer as informer_mod
from app.k8s import watcher
from app.k8s.client import K8sClient
from app.k8s.informer import Informer, WatchDenied, WatchExpired
from app.k8s.watcher import K8sManager
from app.models import K8sCluster, K8sWorkload

DEPLOYMENTS = "/apis/apps/v1/deployments"
PODS = "/api/v1/pods"
ARGO = "/apis/argoproj.io/v1alpha1/applications"


def deployment(name: str, ready: int, **annotations: str) -> dict:
    return {
        "metadata": {"namespace": "apps", "name": name, "annotations": annotations},
        "spec": {"replicas": 1, "template": {"spec": {"containers": [{"image": "x:1"}]}}},
        "status": {"readyReplicas": ready},
    }


def failing_pod(workload: str) -> dict:
    return {
        "metadata": {
            "namespace": "apps",
            "name": f"{workload}-abc-1",
            "ownerReferences": [{"kind": "ReplicaSet", "name": f"{workload}-abc"}],
        },
        "spec": {"containers": []},
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {"name": "c", "state": {"waiting": {"reason": "CrashLoopBackOff"}}}
            ],
        },
    }


class Api:
    """Lists what it holds and streams what `emit` says."""

    def __init__(self) -> None:
        self.items: dict[str, list[dict]] = {}
        self.missing: set[str] = {ARGO}
        self.watch_status = 200
        self.lists = 0
        self.watched_from: dict[str, list[str]] = {}
        self._streams: dict[str, asyncio.Queue] = {}
        self._version = 100

    def _queue(self, path: str) -> asyncio.Queue:
        return self._streams.setdefault(path, asyncio.Queue())

    def emit(self, path: str, kind: str, obj: dict) -> None:
        self._version += 1
        if kind != "ERROR":
            meta = {**obj.get("metadata", {}), "resourceVersion": str(self._version)}
            obj = {**obj, "metadata": meta}
        self._queue(path).put_nowait({"type": kind, "object": obj})

    def close(self, path: str) -> None:
        self._queue(path).put_nowait(None)

    async def _stream(self, path: str) -> AsyncIterator[bytes]:
        while (event := await self._queue(path).get()) is not None:
            yield json.dumps(event).encode() + b"\n"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/version":
            return httpx.Response(200, json={"gitVersion": "v1"})
        if path in self.missing or path.startswith("/apis/metrics.k8s.io"):
            return httpx.Response(404)
        if request.url.params.get("watch") == "true":
            if self.watch_status != 200:
                return httpx.Response(self.watch_status)
            self.watched_from.setdefault(path, []).append(request.url.params["resourceVersion"])
            return httpx.Response(200, content=self._stream(path))
        self.lists += path == DEPLOYMENTS
        return httpx.Response(
            200,
            json={"metadata": {"resourceVersion": "100"}, "items": self.items.get(path, [])},
        )

    def client(self) -> K8sClient:
        return K8sClient("https://k8s.test", transport=httpx.MockTransport(self))


async def until(condition: Callable[[], bool]) -> None:
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met")


# ── the informer alone ───────────────────────────────────────────────────────


def with_informer(api: Api, scenario: Callable[[Informer, asyncio.Task], Awaitable[None]]) -> None:
    async def main() -> None:
        client = api.client()
        informer = Informer(client)
        await informer.relist()
        running = asyncio.create_task(informer.run())
        try:
            await scenario(informer, running)
        finally:
            running.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await running
            await client.close()

    asyncio.run(main())


def names(informer: Informer, resource: str = "deployment") -> list[str]:
    return sorted(row["name"] for row in informer.inventory()[resource] or [])


def test_informer_applies_additions_changes_and_removals():
    api = Api()
    api.items[DEPLOYMENTS] = [deployment("romm", 1)]

    async def scenario(informer: Informer, _: asyncio.Task) -> None:
        assert names(informer) == ["romm"]
        assert informer.inventory()["argo"] is None  # no ArgoCD: absent, not empty

        api.emit(DEPLOYMENTS, "ADDED", deployment("norna", 0))
        await until(lambda: names(informer) == ["norna", "romm"])
        assert informer.changed.is_set()

        api.emit(DEPLOYMENTS, "MODIFIED", deployment("norna", 1))
        await until(
            lambda: any(
                r["name"] == "norna" and r["replicas_ready"] == 1
                for r in informer.inventory()["deployment"] or []
            )
        )
        api.emit(DEPLOYMENTS, "DELETED", deployment("romm", 1))
        await until(lambda: names(informer) == ["norna"])

    with_informer(api, scenario)


def test_an_update_that_changes_nothing_shown_is_not_a_change():
    api = Api()
    api.items[DEPLOYMENTS] = [deployment("romm", 1)]

    async def scenario(informer: Informer, _: asyncio.Task) -> None:
        api.emit(DEPLOYMENTS, "MODIFIED", deployment("romm", 1))
        api.emit(DEPLOYMENTS, "BOOKMARK", {})
        await until(lambda: informer._versions["deployment"] == "102")
        assert not informer.changed.is_set()

    with_informer(api, scenario)


def test_a_closed_watch_reopens_from_the_last_version(monkeypatch):
    monkeypatch.setattr(informer_mod, "REOPEN_PAUSE_S", 0)
    api = Api()

    async def scenario(informer: Informer, running: asyncio.Task) -> None:
        api.emit(DEPLOYMENTS, "ADDED", deployment("romm", 1))
        await until(lambda: names(informer) == ["romm"])
        api.close(DEPLOYMENTS)
        await until(lambda: len(api.watched_from[DEPLOYMENTS]) == 2)
        assert api.watched_from[DEPLOYMENTS] == ["100", "101"]
        assert not running.done()

    with_informer(api, scenario)


def test_an_expired_version_and_a_refused_watch_end_the_run():
    api = Api()

    async def expired(informer: Informer, running: asyncio.Task) -> None:
        api.emit(PODS, "ERROR", {"code": 410, "message": "too old resource version"})
        with pytest.raises(WatchExpired):
            await running

    with_informer(api, expired)

    refused = Api()
    refused.watch_status = 403

    async def denied(informer: Informer, running: asyncio.Task) -> None:
        with pytest.raises(WatchDenied):
            await running

    with_informer(refused, denied)


# ── the loop ─────────────────────────────────────────────────────────────────


@pytest.fixture
def cluster_id(client) -> int:
    with session_scope() as session:
        cluster = K8sCluster(name="k3s@test", api_url="https://k8s.test")
        session.add(cluster)
        session.flush()
        return cluster.id


def ready_of(name: str) -> int | None:
    with session_scope() as session:
        row = session.query(K8sWorkload).filter_by(name=name).one_or_none()
        return row.replicas_ready if row else None


def with_manager(api: Api, monkeypatch, scenario) -> None:  # noqa: ANN001
    monkeypatch.setattr(K8sClient, "from_cluster", classmethod(lambda cls, *a, **k: api.client()))

    async def main() -> None:
        bus = EventBus()
        manager = K8sManager(bus)
        await manager.start()
        try:
            await scenario(manager, bus)
        finally:
            await manager.stop()

    asyncio.run(main())


def test_a_change_reaches_the_tables_without_waiting_for_the_tick(cluster_id, monkeypatch):
    monkeypatch.setattr(watcher, "SETTLE_S", 0.01)  # the tick stays at 30 s
    api = Api()
    api.items[DEPLOYMENTS] = [deployment("romm", 1)]

    async def scenario(manager: K8sManager, bus: EventBus) -> None:
        await until(lambda: ready_of("romm") == 1)
        events = bus.subscribe()
        api.emit(DEPLOYMENTS, "MODIFIED", deployment("romm", 0))
        await until(lambda: ready_of("romm") == 0)
        await until(lambda: events.qsize() > 0)
        assert events.get_nowait().topic == "k8s.synced"
        assert api.lists == 1  # not another list

    with_manager(api, monkeypatch, scenario)


def test_watched_changes_do_not_hurry_the_failure_count(cluster_id, monkeypatch):
    """Two syncs in a row make a workload "failing". Watches can reconcile
    several times in the first seconds of a hiccup, and none of them counts."""
    monkeypatch.setattr(watcher, "SETTLE_S", 0.01)
    api = Api()
    api.items[DEPLOYMENTS] = [deployment("romm", 1)]

    async def scenario(manager: K8sManager, bus: EventBus) -> None:
        await until(lambda: ready_of("romm") == 1)
        events = bus.subscribe()
        api.emit(PODS, "ADDED", failing_pod("romm"))
        for ready in (0, 1, 0, 1, 0):
            api.emit(DEPLOYMENTS, "MODIFIED", deployment("romm", ready))
            await until(lambda ready=ready: ready_of("romm") == ready)
        topics = {events.get_nowait().topic for _ in range(events.qsize())}
        assert topics == {"k8s.synced"}

        # Two ticks later it is news.
        monkeypatch.setattr(watcher, "SYNC_INTERVAL_S", 0.05)
        manager._tasks.pop(cluster_id).cancel()
        await manager.refresh()
        seen: list[str] = []

        def failing() -> bool:
            seen.extend(events.get_nowait().topic for _ in range(events.qsize()))
            return "k8s.workload.failing" in seen

        api.items[PODS] = [failing_pod("romm")]
        await until(failing)

    with_manager(api, monkeypatch, scenario)


def test_a_token_that_may_not_watch_is_polled(cluster_id, monkeypatch):
    monkeypatch.setattr(watcher, "SYNC_INTERVAL_S", 0.02)
    api = Api()
    api.watch_status = 403
    api.items[DEPLOYMENTS] = [deployment("romm", 1)]

    async def scenario(manager: K8sManager, bus: EventBus) -> None:
        await until(lambda: cluster_id in manager._poll_only)
        api.items[DEPLOYMENTS] = [deployment("romm", 0)]
        await until(lambda: ready_of("romm") == 0)

    with_manager(api, monkeypatch, scenario)


def test_new_credentials_reopen_the_client(cluster_id, monkeypatch):
    monkeypatch.setattr(watcher, "SYNC_INTERVAL_S", 0.05)
    api = Api()

    async def scenario(manager: K8sManager, bus: EventBus) -> None:
        await until(lambda: api.lists == 1)
        with session_scope() as session:
            session.get(K8sCluster, cluster_id).token = "new"
        await until(lambda: api.lists >= 2)

    with_manager(api, monkeypatch, scenario)


def test_a_deploy_is_told_from_tick_to_tick(client, cluster_id):
    """The watches move the tables while a sync operation runs. The next tick
    must still see it as new, and what the images were before it."""
    from app.k8s.watcher import Trackers, reconcile

    def inventory(image: str, op: dict) -> dict:
        app = {
            "metadata": {"namespace": "argocd", "name": "romm"},
            "status": {
                "sync": {"status": "Synced", "revision": "b"},
                "health": {"status": "Healthy"},
                "operationState": op,
                "resources": [{"kind": "Deployment", "namespace": "apps", "name": "romm"}],
            },
        }
        workload = deployment("romm", 1)
        workload["spec"]["template"]["spec"]["containers"][0]["image"] = image
        empty: dict[str, list[dict] | None] = {name: [] for name in informer_mod.RESOURCES}
        return {
            **empty,
            "deployment": [informer_mod.RESOURCES["deployment"].map(workload)],
            "argo": [informer_mod.RESOURCES["argo"].map(app)],
        }

    old = {"phase": "Succeeded", "startedAt": "2026-12-23T10:00:00Z"}
    new = {
        "phase": "Succeeded",
        "startedAt": "2026-12-23T11:00:00Z",
        "finishedAt": "2026-12-23T11:00:09Z",
    }
    bus = EventBus()
    events = bus.subscribe()
    trackers = Trackers()

    async def main() -> None:
        await reconcile(cluster_id, inventory("romm:1", old), {}, bus, trackers)
        while events.qsize():
            events.get_nowait()
        running = {"phase": "Running", "startedAt": new["startedAt"]}
        await reconcile(cluster_id, inventory("romm:1", running), {}, bus, trackers, tick=False)
        await reconcile(cluster_id, inventory("romm:2", new), {}, bus, trackers, tick=False)
        between = [events.get_nowait().topic for _ in range(events.qsize())]
        assert not [t for t in between if t.startswith("deploy.")]
        await reconcile(cluster_id, inventory("romm:2", new), {}, bus, trackers)

    asyncio.run(main())
    deploys = [e for e in (events.get_nowait() for _ in range(events.qsize()))]
    deploys = [e for e in deploys if e.topic.startswith("deploy.")]
    assert [e.topic for e in deploys] == ["deploy.finished"]
    assert deploys[0].data["version"] == "2"
    assert deploys[0].data["images"][0]["from"] == "romm:1"
