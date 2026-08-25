import json

import httpx
import pytest

from app.k8s import mapper, ops


def pod(name: str, ready: bool = True, waiting_reason: str | None = None, owner="romm-abc") -> dict:
    state = {"waiting": {"reason": waiting_reason}} if waiting_reason else {"running": {}}
    return {
        "metadata": {
            "namespace": "media",
            "name": name,
            "labels": {"app": "romm"},
            "ownerReferences": [{"kind": "ReplicaSet", "name": owner}],
        },
        "spec": {"nodeName": "ginnugagap"},
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {
                    "name": "romm",
                    "ready": ready,
                    "restartCount": 3,
                    "image": "romm:4.6",
                    "state": state,
                }
            ],
        },
    }


def deployment(ready: int) -> dict:
    return {
        "metadata": {"namespace": "media", "name": "romm"},
        "spec": {"replicas": 1, "selector": {"matchLabels": {"app": "romm"}}},
        "status": {"readyReplicas": ready},
    }


class FakeApi:
    """A cluster with one deployment whose pod is replaced after deletion."""

    def __init__(self) -> None:
        self.pods = {"romm-abc-1": pod("romm-abc-1")}
        self.deleted: list[str] = []
        self.posted: list[dict] = []
        self.polls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "DELETE" and path.startswith("/api/v1/namespaces/media/pods/"):
            name = path.rsplit("/", 1)[1]
            self.deleted.append(name)
            self.pods.pop(name, None)
            # The controller replaces it on the next look.
            self.pods[name + "-new"] = pod(name + "-new")
            return httpx.Response(200, json={})
        if path == "/apis/apps/v1/namespaces/media/deployments/romm":
            self.polls += 1
            return httpx.Response(200, json=deployment(ready=len(self.pods)))
        if path == "/api/v1/namespaces/media/pods":
            assert request.url.params["labelSelector"] == "app=romm"
            return httpx.Response(200, json={"items": list(self.pods.values())})
        if path == "/apis/batch/v1/namespaces/backup/cronjobs/volume-backup":
            return httpx.Response(
                200,
                json={
                    "metadata": {"name": "volume-backup", "uid": "uid-1"},
                    "spec": {
                        "jobTemplate": {
                            "metadata": {"labels": {"app": "backup"}},
                            "spec": {"template": {"spec": {"containers": []}}},
                        }
                    },
                },
            )
        if request.method == "POST" and path == "/apis/batch/v1/namespaces/backup/jobs":
            self.posted.append(json.loads(request.content))
            return httpx.Response(201, json={})
        if path == "/api/v1/namespaces/media/events":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "type": "Warning",
                            "reason": "BackOff",
                            "message": "Back-off restarting failed container",
                            "lastTimestamp": "2026-08-25T10:00:00Z",
                            "involvedObject": {"kind": "Pod", "name": "romm-abc-1"},
                        },
                        {
                            "type": "Warning",
                            "reason": "Unrelated",
                            "message": "someone else",
                            "lastTimestamp": "2026-08-25T11:00:00Z",
                            "involvedObject": {"kind": "Pod", "name": "other"},
                        },
                    ]
                },
            )
        if path == "/api/v1/namespaces/media/pods/romm-abc-1/log":
            assert request.url.params["tailLines"] == "50"
            return httpx.Response(200, content=b"hello\nworld\n")
        return httpx.Response(404, json={"message": f"no route {request.method} {path}"})


@pytest.fixture
def cluster(client, monkeypatch):
    from app.db import session_scope
    from app.models import K8sCluster

    api = FakeApi()
    monkeypatch.setattr(ops, "transport", httpx.MockTransport(api.handler))
    monkeypatch.setattr(ops, "POLL_INTERVAL_S", 0.0)
    with session_scope() as session:
        row = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(row)
        session.flush()
        cluster_id = row.id
    return cluster_id, api


async def test_rolling_restart_deletes_and_waits(cluster):
    cluster_id, api = cluster
    lines: list[str] = []
    result = await ops.rolling_restart(cluster_id, "deployment", "media", "romm", lines.append)
    assert api.deleted == ["romm-abc-1"]
    assert result["pods"] == ["romm-abc-1"]
    assert result["ready"] == 1
    assert api.polls >= 2  # looked before and after the deletion
    assert any("deleting pod romm-abc-1" in line for line in lines)


async def test_run_cronjob_posts_an_owned_job(cluster):
    cluster_id, api = cluster
    name = await ops.run_cronjob(cluster_id, "backup", "volume-backup")
    assert name.startswith("volume-backup-manual-")
    job = api.posted[0]
    assert job["metadata"]["name"] == name
    assert job["metadata"]["labels"] == {"app": "backup", "bifrost.io/manual": "true"}
    owner = job["metadata"]["ownerReferences"][0]
    assert owner["kind"] == "CronJob" and owner["controller"] is True and owner["uid"] == "uid-1"
    assert job["spec"] == {"template": {"spec": {"containers": []}}}


async def test_describe_filters_events_to_the_workload(cluster):
    cluster_id, api = cluster
    described = await ops.describe(cluster_id, "deployment", "media", "romm")
    assert [p["name"] for p in described["pods"]] == ["romm-abc-1"]
    assert described["pods"][0]["containers"][0]["restarts"] == 3
    assert [e["reason"] for e in described["events"]] == ["BackOff"]


async def test_log_lines_reads_pod_logs(cluster):
    cluster_id, _ = cluster
    lines = [line async for line in ops.log_lines(cluster_id, "media", "romm-abc-1", tail=50)]
    assert lines == ["hello", "world"]


def test_map_pod_container_states_and_reason():
    mapped = mapper.map_pod(pod("romm-x", ready=False, waiting_reason="CrashLoopBackOff"))
    assert mapped["ready"] is False
    assert mapped["container_states"] == [
        {
            "name": "romm",
            "ready": False,
            "restarts": 3,
            "state": "waiting",
            "reason": "CrashLoopBackOff",
            "message": None,
            "exit_code": None,
            "image": "romm:4.6",
            "image_digest": None,
        }
    ]
    assert mapper.pod_reason(mapped["container_states"]) == "CrashLoopBackOff"
    assert mapper.pod_reason(mapper.map_pod(pod("ok"))["container_states"]) is None


def test_service_card_carries_the_pod_reason(client):
    from app.bus import EventBus
    from app.db import session_scope
    from app.k8s.watcher import sync_cluster_once
    from app.models import K8sCluster
    from tests.test_k8s import FakeK8s

    with session_scope() as session:
        row = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(row)
        session.flush()
        cluster_id = row.id
    fake = FakeK8s(
        {
            "/apis/apps/v1/deployments": [
                {
                    "metadata": {"namespace": "media", "name": "romm"},
                    "spec": {"replicas": 1, "template": {"spec": {"containers": []}}},
                    "status": {"readyReplicas": 0},
                }
            ],
            "/api/v1/pods": [pod("romm-abc-1", ready=False, waiting_reason="ImagePullBackOff")],
        }
    )
    client.portal.call(sync_cluster_once, cluster_id, fake, EventBus())
    pods = client.get("/api/v1/k8s/pods").json()
    assert pods[0]["container_states"][0]["reason"] == "ImagePullBackOff"
    card = next(
        c for c in client.get("/api/v1/snapshot").json()["service_cards"] if c["name"] == "romm"
    )
    assert card["health"] == "unhealthy"
    assert card["reason"] == "ImagePullBackOff"
