"""WorkloadHealthTracker, and both trackers wired through sync_cluster_once."""

import asyncio
import copy
import json

from app.k8s.deploys import WorkloadHealthTracker
from tests.test_deploys import BASE, REV_A

W = {
    "kind": "deployment",
    "namespace": "apps",
    "name": "berserk",
    "replicas_desired": 1,
    "replicas_ready": 1,
    "images_json": json.dumps(["ghcr.io/x/berserk:0.44.0"]),
}
RES = ("deployment", "apps", "berserk")
CRASH = {RES: ("CrashLoopBackOff", 5)}


def test_prime_debounce_recover():
    tracker = WorkloadHealthTracker()
    assert tracker.observe(1, [W], {}) == []  # prime
    down = dict(W, replicas_ready=0)
    assert tracker.observe(1, [down], CRASH) == []  # 1st sighting: debounce
    out = tracker.observe(1, [down], CRASH)
    assert [t for t, _ in out] == ["k8s.workload.failing"]
    data = out[0][1]
    assert data["card_id"] == "k8s:1:deployment:apps:berserk"
    assert data["reason"] == "CrashLoopBackOff" and data["restarts"] == 5
    assert data["image"] == "ghcr.io/x/berserk:0.44.0"
    assert tracker.observe(1, [down], CRASH) == []  # still failing: once
    assert tracker.observe(1, [down], {}) == []  # no reason, but not ready yet
    out = tracker.observe(1, [W], {})
    assert [t for t, _ in out] == ["k8s.workload.recovered"]


def test_failing_at_start_is_primed_and_recovery_still_announced():
    tracker = WorkloadHealthTracker()
    down = dict(W, replicas_ready=0)
    assert tracker.observe(1, [down], CRASH) == []
    assert tracker.observe(1, [down], CRASH) == []
    assert [t for t, _ in tracker.observe(1, [W], {})] == ["k8s.workload.recovered"]


def test_flapping_reason_restarts_debounce():
    tracker = WorkloadHealthTracker()
    tracker.observe(1, [W], {})
    assert tracker.observe(1, [W], {RES: ("ImagePullBackOff", 0)}) == []
    assert tracker.observe(1, [W], {RES: ("ErrImagePull", 0)}) == []
    out = tracker.observe(1, [W], {RES: ("ErrImagePull", 0)})
    assert [t for t, _ in out] == ["k8s.workload.failing"]


def test_sync_publishes_deploy_and_health_events(client):
    """End to end through sync_cluster_once with a fake API."""
    from app.bus import EventBus
    from app.db import session_scope
    from app.k8s.watcher import Trackers, sync_cluster_once
    from app.models import K8sCluster
    from tests.test_k8s import FakeK8s

    with session_scope() as session:
        cluster = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(cluster)
        session.flush()
        cluster_id = cluster.id

    def deployment(tag: str) -> dict:
        return {
            "metadata": {"namespace": "apps", "name": "berserk", "labels": {}, "annotations": {}},
            "spec": {
                "replicas": 1,
                "template": {"spec": {"containers": [{"image": f"ghcr.io/x/berserk:{tag}"}]}},
            },
            "status": {"readyReplicas": 1},
        }

    old_app = copy.deepcopy(BASE)
    old_app["status"]["operationState"]["startedAt"] = "2026-12-19T09:00:00Z"
    old_app["status"]["operationState"]["syncResult"]["revision"] = REV_A
    paths = {
        "/apis/apps/v1/deployments": [deployment("0.43.0")],
        "/apis/argoproj.io/v1alpha1/applications": [old_app],
    }
    trackers = Trackers()
    bus = EventBus()
    queue = bus.subscribe()
    asyncio.run(sync_cluster_once(cluster_id, FakeK8s(paths), bus, trackers))  # type: ignore[arg-type]
    first = [queue.get_nowait().topic for _ in range(queue.qsize())]
    assert not [t for t in first if t.startswith("deploy.")]  # priming

    paths["/apis/apps/v1/deployments"] = [deployment("0.44.0")]
    paths["/apis/argoproj.io/v1alpha1/applications"] = [copy.deepcopy(BASE)]
    asyncio.run(sync_cluster_once(cluster_id, FakeK8s(paths), bus, trackers))  # type: ignore[arg-type]
    events = [queue.get_nowait() for _ in range(queue.qsize())]
    deploys = [e for e in events if e.topic.startswith("deploy.")]
    assert [e.topic for e in deploys] == ["deploy.finished"]
    data = deploys[0].data
    assert data["version"] == "0.44.0" and data["cluster_id"] == cluster_id
    assert data["commit_subject"] is None and data["requested_by"] is None
