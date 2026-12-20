import copy
import json

import httpx

from app.config import settings
from app.k8s import live, ops
from tests.authutil import OP, oidc, operator  # noqa: F401 — fixtures
from tests.test_gitops_actions import gitops, gitops_origin  # noqa: F401 — fixtures

LIVE_DEPLOYMENT = {
    "apiVersion": "apps/v1",
    "kind": "Deployment",
    "metadata": {
        "name": "romm",
        "namespace": "apps",
        "uid": "u-1",
        "resourceVersion": "12345",
        "generation": 3,
        "creationTimestamp": "2026-01-01T00:00:00Z",
        "managedFields": [{"manager": "argocd"}],
        "labels": {"app.kubernetes.io/instance": "romm", "app": "romm"},
        "annotations": {
            "deployment.kubernetes.io/revision": "3",
            "kubectl.kubernetes.io/last-applied-configuration": "{}",
        },
    },
    "spec": {
        "replicas": 1,
        "progressDeadlineSeconds": 600,
        "selector": {"matchLabels": {"app": "romm"}},
        "template": {
            "metadata": {"labels": {"app": "romm"}},
            "spec": {
                "containers": [
                    {
                        "name": "romm",
                        "image": "rommapp/romm:5.2.0",
                        "imagePullPolicy": "IfNotPresent",
                        "resources": {},
                        "terminationMessagePath": "/dev/termination-log",
                    }
                ],
                "restartPolicy": "Always",
            },
        },
    },
    "status": {"readyReplicas": 1},
}


class FakeCluster:
    def __init__(self) -> None:
        self.deployment: dict | None = copy.deepcopy(LIVE_DEPLOYMENT)

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/apis/apps/v1/namespaces/apps/deployments/romm":
            if self.deployment is None:
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, json=self.deployment)
        if path == "/api/v1/namespaces/apps/secrets/romm-secrets":
            return httpx.Response(
                200,
                json={
                    "apiVersion": "v1",
                    "kind": "Secret",
                    "metadata": {"name": "romm-secrets", "namespace": "apps", "uid": "u-2"},
                    "type": "Opaque",
                    "data": {"DB_PASSWD": "aHVudGVyMg=="},
                },
            )
        return httpx.Response(404, json={"message": f"no route {path}"})


def seed_cluster(client, monkeypatch) -> tuple[int, FakeCluster]:
    from app.db import session_scope
    from app.models import K8sCluster, K8sWorkload

    api = FakeCluster()
    monkeypatch.setattr(ops, "transport", httpx.MockTransport(api.handler))
    live._drifted.clear()
    with session_scope() as session:
        cluster = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(cluster)
        session.flush()
        session.add(
            K8sWorkload(
                cluster_id=cluster.id,
                kind="deployment",
                namespace="apps",
                name="romm",
                replicas_desired=1,
                replicas_ready=1,
                images_json=json.dumps(["rommapp/romm:5.2.0"]),
            )
        )
        return cluster.id, api


def test_neat_drops_server_noise_and_defaults():
    manifest = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "romm", "namespace": "apps"},
        "spec": {"template": {"spec": {"containers": [{"name": "romm", "image": "x:1"}]}}},
    }
    cleaned = live.neat(copy.deepcopy(LIVE_DEPLOYMENT), template=manifest)
    assert cleaned == {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "romm", "namespace": "apps"},
        "spec": {
            "template": {"spec": {"containers": [{"name": "romm", "image": "rommapp/romm:5.2.0"}]}}
        },
    }
    # Without a template only the server-side noise goes; the ArgoCD tracking
    # label stays (nothing says it is unwanted).
    plain = live.neat(copy.deepcopy(LIVE_DEPLOYMENT))
    assert "status" not in plain
    assert "managedFields" not in plain["metadata"]
    assert plain["metadata"]["labels"] == {"app.kubernetes.io/instance": "romm", "app": "romm"}
    assert "annotations" not in plain["metadata"]
    assert plain["spec"]["progressDeadlineSeconds"] == 600
    secret = live.neat({"kind": "Secret", "data": {"k": "v"}, "stringData": {"p": "q"}})
    assert secret == {"kind": "Secret", "data": {"k": "***"}, "stringData": {"p": "***"}}


def test_diff_is_empty_when_live_matches_git(client, monkeypatch, gitops):  # noqa: F811
    cluster_id, api = seed_cluster(client, monkeypatch)
    target = f"k8s:{cluster_id}:deployment:apps:romm"
    body = client.get("/api/v1/gitops/diff", params={"target": target}).json()
    assert body["file"] == "k8s/apps/romm/deployment.yaml"
    assert body["doc"] == 0
    assert body["drifted"] is False
    assert body["diff"] == ""
    assert "image: rommapp/romm:5.2.0" in body["git_yaml"]
    assert "progressDeadlineSeconds" not in body["live_yaml"]

    # A different running image is drift the diff shows, defaults still not.
    api.deployment["spec"]["template"]["spec"]["containers"][0]["image"] = "rommapp/romm:5.3.0"
    body = client.get("/api/v1/gitops/diff", params={"target": target}).json()
    assert body["drifted"] is True
    assert "-      - image: rommapp/romm:5.2.0" in body["diff"]
    assert "+      - image: rommapp/romm:5.3.0" in body["diff"]
    assert "progressDeadlineSeconds" not in body["diff"]
    assert body["diff"].startswith("--- a/k8s/apps/romm/deployment.yaml")

    # The sweep feeds the card flag and announces the cluster.
    events_before = len(client.get("/api/v1/events").json())
    flags = client.portal.call(live.sweep_once, client.app.state.bus)
    assert flags == {target: True}
    cards = client.get("/api/v1/snapshot").json()["service_cards"]
    card = next(c for c in cards if c["id"] == target)
    assert card["drifted"] is True
    # Back in line → flag flips, one more k8s.drift.updated on the bus (not
    # persisted, so we assert the flag map and that events did not grow).
    api.deployment["spec"]["template"]["spec"]["containers"][0]["image"] = "rommapp/romm:5.2.0"
    assert client.portal.call(live.sweep_once, client.app.state.bus) == {target: False}
    assert live.drifted_for(target) is False
    assert len(client.get("/api/v1/events").json()) == events_before


def test_diff_not_found_cases(client, monkeypatch, gitops):  # noqa: F811
    cluster_id, api = seed_cluster(client, monkeypatch)
    # No manifest in the repo for this one.
    response = client.get(
        "/api/v1/gitops/diff", params={"target": f"k8s:{cluster_id}:deployment:apps:ghost"}
    )
    assert response.status_code == 404
    # Manifest exists, live object gone.
    api.deployment = None
    response = client.get(
        "/api/v1/gitops/diff", params={"target": f"k8s:{cluster_id}:deployment:apps:romm"}
    )
    assert response.status_code == 404
    assert client.get("/api/v1/gitops/diff", params={"target": "nope"}).status_code == 422


def test_diff_without_gitops_repo(client, monkeypatch):
    cluster_id, _ = seed_cluster(client, monkeypatch)
    monkeypatch.setattr(settings, "gitops_repo", "")
    response = client.get(
        "/api/v1/gitops/diff", params={"target": f"k8s:{cluster_id}:deployment:apps:romm"}
    )
    assert response.status_code == 404
    assert client.portal.call(live.sweep_once, client.app.state.bus) == {}


def test_live_yaml_is_operator_gated_and_masks_secrets(client, monkeypatch, gitops):  # noqa: F811
    cluster_id, _ = seed_cluster(client, monkeypatch)
    target = f"k8s:{cluster_id}:secret:apps:romm-secrets"
    assert client.get("/api/v1/k8s/yaml", params={"target": target}).status_code == 401
    body = client.get("/api/v1/k8s/yaml", params={"target": target}, headers=OP).json()
    assert body["kind"] == "secret" and body["name"] == "romm-secrets"
    assert "DB_PASSWD: '***'" in body["yaml"]
    assert "aHVudGVyMg" not in body["yaml"]
    assert "uid" not in body["yaml"]
    # Off → the endpoint does not exist.
    monkeypatch.setattr(settings, "oidc_issuer", "")
    assert client.get("/api/v1/k8s/yaml", params={"target": target}).status_code == 404
