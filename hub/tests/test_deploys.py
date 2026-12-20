"""DeployTracker on recorded sequences (docs/notifications.md › Deploy detection).

Applications are built in the real `kubectl get application -o json` shape and
go through mapper.map_argo_app, like the watcher does."""

import copy
import json
from pathlib import Path

from app.k8s import mapper
from app.k8s.deploys import ArgoState, DeployTracker, workload_reasons

FIXTURES = Path(__file__).parent / "fixtures" / "argo"
BASE = json.loads((FIXTURES / "app-synced-v2.13.json").read_text())
REV_A = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
REV_B = "e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f3"
T0 = 1_797_760_980  # 2026-12-20 10:03 UTC
RES = ("deployment", "apps", "berserk")


def app(
    name: str = "berserk",
    *,
    revision: str = REV_B,
    health: str = "Healthy",
    phase: str | None = "Succeeded",
    started: str | None = "2026-12-20T10:00:28Z",
    finished: str | None = "2026-12-20T10:00:31Z",
    message: str = "successfully synced (all tasks run)",
) -> dict:
    obj = copy.deepcopy(BASE)
    obj["metadata"]["name"] = name
    status = obj["status"]
    status["sync"]["revision"] = revision
    status["health"]["status"] = health
    if phase is None:
        status.pop("operationState")
    else:
        op = status["operationState"]
        op.update({"phase": phase, "startedAt": started, "message": message})
        if finished:
            op["finishedAt"] = finished
        else:
            op.pop("finishedAt", None)
        op["syncResult"]["revision"] = revision
    for r in status["resources"]:
        if r["kind"] == "Deployment":
            r["name"] = name
    return obj


def states(*objs: dict) -> dict[str, ArgoState]:
    return {s.name: s for s in (ArgoState.of(mapper.map_argo_app(o)) for o in objs)}


def images(tag: str, name: str = "berserk") -> dict:
    return {("deployment", "apps", name): [f"ghcr.io/x/{name}:{tag}"]}


def test_mapper_keeps_workload_resources_only():
    row = mapper.map_argo_app(BASE)
    assert json.loads(row["resources_json"]) == [
        {"kind": "deployment", "namespace": "apps", "name": "berserk"}
    ]
    state = ArgoState.of(row)
    assert state.op_phase == "Succeeded" and state.op_revision == REV_B
    assert state.op_started == "2026-12-20T10:00:28Z"


def test_quick_sync_between_polls_is_one_finished():
    tracker = DeployTracker()
    before = states(
        app(revision=REV_A, started="2026-12-19T09:00:00Z", finished="2026-12-19T09:00:05Z")
    )
    after = states(app())
    events = tracker.observe(1, before, after, images("0.43.0"), images("0.44.0"), T0)
    assert [t for t, _ in events] == ["deploy.finished"]
    data = events[0][1]
    assert data["version"] == "0.44.0" and data["app"] == "berserk"
    assert data["from_revision"] == REV_A and data["to_revision"] == REV_B
    assert data["images"][0]["from"].endswith(":0.43.0") and data["duration_s"] == 3
    assert data["stale"] is False and data["namespace"] == "apps"
    assert tracker.pending == {}


def test_slow_rollout_started_then_finished():
    tracker = DeployTracker()
    old = app(revision=REV_A, started="2026-12-19T09:00:00Z", finished="2026-12-19T09:00:05Z")
    running = app(phase="Running", health="Progressing", finished=None)
    done_progressing = app(health="Progressing")
    done = app()
    e1 = tracker.observe(1, states(old), states(running), images("0.43.0"), images("0.44.0"), T0)
    assert [t for t, _ in e1] == ["deploy.started"]
    e2 = tracker.observe(
        1, states(running), states(done_progressing), images("0.44.0"), images("0.44.0"), T0 + 30
    )
    assert e2 == []  # Succeeded but not Healthy yet
    e3 = tracker.observe(
        1, states(done_progressing), states(done), images("0.44.0"), images("0.44.0"), T0 + 60
    )
    assert [t for t, _ in e3] == ["deploy.finished"]
    assert e3[0][1]["images"][0]["from"].endswith(":0.43.0")  # images from the start


def test_failed_operation():
    tracker = DeployTracker()
    before = states(app(revision=REV_A, started="2026-12-19T09:00:00Z"))
    after = states(app(phase="Failed", message="one or more objects failed to apply"))
    events = tracker.observe(1, before, after, images("1"), images("1"), T0)
    assert [t for t, _ in events] == ["deploy.failed"]
    assert events[0][1]["reason"] == "one or more objects failed to apply"


def test_degraded_three_syncs_fails_with_pod_reason():
    tracker = DeployTracker()
    old = states(app(revision=REV_A, started="2026-12-19T09:00:00Z"))
    degraded = states(app(health="Degraded"))
    reasons = {RES: ("CrashLoopBackOff", 4)}
    out = tracker.observe(1, old, degraded, images("1"), images("2"), T0, reasons)
    assert [t for t, _ in out] == ["deploy.started"]
    assert tracker.observe(1, degraded, degraded, images("2"), images("2"), T0 + 30, reasons) == []
    out = tracker.observe(1, degraded, degraded, images("2"), images("2"), T0 + 60, reasons)
    assert [t for t, _ in out] == ["deploy.failed"]
    assert out[0][1]["reason"] == "Degraded: CrashLoopBackOff"


def test_timeout():
    tracker = DeployTracker(timeout_s=600)
    old = states(app(revision=REV_A, started="2026-12-19T09:00:00Z"))
    stuck = states(app(health="Progressing"))
    tracker.observe(1, old, stuck, images("1"), images("2"), T0)
    assert tracker.observe(1, stuck, stuck, images("2"), images("2"), T0 + 300) == []
    out = tracker.observe(1, stuck, stuck, images("2"), images("2"), T0 + 601)
    assert [t for t, _ in out] == ["deploy.failed"]
    assert out[0][1]["timeout_min"] == 10 and out[0][1]["reason"] is None


def test_revision_only_commit_across_many_apps_is_silent():
    """A mono-repo commit moves every app's sync.revision; no operation runs."""
    tracker = DeployTracker()
    names = [f"app{i}" for i in range(30)]
    before = states(*(app(n, revision=REV_A) for n in names))
    after = states(*(app(n, revision=REV_B) for n in names))
    # same operationState (startedAt unchanged) on both sides
    for n in names:
        after[n] = ArgoState(**{**after[n].__dict__, "op_started": before[n].op_started})
    assert tracker.observe(1, before, after, {}, {}, T0) == []


def test_config_only_sync_is_synced():
    tracker = DeployTracker()
    before = states(app(revision=REV_A, started="2026-12-19T09:00:00Z"))
    events = tracker.observe(1, before, states(app()), images("1"), images("1"), T0)
    assert [t for t, _ in events] == ["deploy.synced"]


def test_new_app_and_new_cluster_prime_silently():
    tracker = DeployTracker()
    assert tracker.observe(1, {}, states(app(), app("other")), {}, images("1"), T0) == []
    # …unless the operation is still running.
    running = states(app("fresh", phase="Running", health="Progressing", finished=None))
    out = tracker.observe(1, {}, running, {}, images("1", "fresh"), T0)
    assert [t for t, _ in out] == ["deploy.started"]


def test_restart_edge():
    """The hub restarted while an operation ran; it finished before the first
    sync. Same startedAt, Running → Succeeded: still announced."""
    tracker = DeployTracker()
    running = states(app(phase="Running", health="Progressing", finished=None))
    done = states(app())
    out = tracker.observe(1, running, done, images("0.44.0"), images("0.44.0"), T0)
    assert [t for t, _ in out] == ["deploy.finished"]
    assert out[0][1]["images_before_unknown"] is True


def test_stale_when_observed_late():
    tracker = DeployTracker()
    before = states(app(revision=REV_A, started="2026-12-19T09:00:00Z"))
    out = tracker.observe(1, before, states(app()), images("1"), images("2"), T0 + 7200)
    assert out[0][1]["stale"] is True


def test_app_removed_drops_pending():
    tracker = DeployTracker()
    old = states(app(revision=REV_A, started="2026-12-19T09:00:00Z"))
    tracker.observe(1, old, states(app(health="Progressing")), images("1"), images("2"), T0)
    assert tracker.pending
    assert tracker.observe(1, old, {}, {}, {}, T0 + 30) == []
    assert tracker.pending == {}


def test_workload_reasons_rollup():
    pods = [
        {
            "namespace": "apps",
            "owner_kind": "ReplicaSet",
            "owner_name": "berserk-7d9f",
            "restarts": 3,
            "container_states_json": json.dumps(
                [{"state": "waiting", "reason": "CrashLoopBackOff"}]
            ),
        },
        {
            "namespace": "apps",
            "owner_kind": "ReplicaSet",
            "owner_name": "berserk-7d9f",
            "restarts": 1,
            "container_states_json": json.dumps(
                [{"state": "waiting", "reason": "ContainerCreating"}]
            ),
        },
    ]
    assert workload_reasons(pods) == {RES: ("CrashLoopBackOff", 4)}
