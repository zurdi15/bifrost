import json
import subprocess
import time

import httpx
import pytest

from app.config import settings
from app.gitops import worker as gitops_worker
from tests.conftest import agent_headers, hello_frame
from tests.test_containers import wait_for

OP = {"X-Bifrost-Operator": "s3cret"}


def _run(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def gitops_origin(tmp_path):
    """A bare GitOps repo seeded with a compose file and a k8s manifest."""
    bare = tmp_path / "ginnungagap.git"
    bare.mkdir()
    _run("git", "init", "--bare", "--initial-branch=main", ".", cwd=bare)
    seed = tmp_path / "seed"
    seed.mkdir()
    _run("git", "init", "--initial-branch=main", ".", cwd=seed)
    _run("git", "config", "user.email", "s@t", cwd=seed)
    _run("git", "config", "user.name", "s", cwd=seed)
    (seed / "docker" / "bifrost").mkdir(parents=True)
    (seed / "docker" / "bifrost" / "docker-compose.hub.yml").write_text(
        "services:\n  bifrost-hub:\n    image: ghcr.io/zurdi15/bifrost-hub:0.33.1\n"
    )
    (seed / "k8s" / "apps" / "romm").mkdir(parents=True)
    (seed / "k8s" / "apps" / "romm" / "deployment.yaml").write_text(
        "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: romm\n  namespace: apps\n"
        "spec:\n  template:\n    spec:\n      containers:\n      - name: romm\n"
        "        image: rommapp/romm:5.2.0\n"
    )
    _run("git", "add", "-A", cwd=seed)
    _run("git", "commit", "-m", "seed", cwd=seed)
    _run("git", "remote", "add", "origin", str(bare), cwd=seed)
    _run("git", "push", "-u", "origin", "main", cwd=seed)
    return bare


@pytest.fixture
def gitops(client, tmp_path, monkeypatch, gitops_origin):
    monkeypatch.setattr(settings, "operator_key", "s3cret")
    monkeypatch.setattr(settings, "gitops_repo", f"file://{gitops_origin}")
    monkeypatch.setattr(settings, "gitops_branch", "main")
    # gitops_dir derives from data_dir, which conftest already points at tmp.
    # A fresh facade pointing at the tmp repo, fetched once.
    facade = gitops_worker.Gitops(client.app.state.bus)
    client.app.state.gitops = facade
    gitops_worker.current = facade
    client.portal.call(facade.fetch)
    yield facade, gitops_origin
    gitops_worker.current = None


def compose_container(remote: str) -> dict:
    return {
        "container_id": "hub123",
        "name": "bifrost-hub",
        "image": "ghcr.io/zurdi15/bifrost-hub:0.33.1",
        "state": "running",
        "health": "healthy",
        "ports": ["8000:8000/tcp"],
        "labels": {},
        "started_at": 1700000000,
        "compose": {
            "project": "bifrost",
            "service": "bifrost-hub",
            "working_dir": "/srv/ginnungagap/docker/bifrost",
            "config_files": ["/srv/ginnungagap/docker/bifrost/docker-compose.hub.yml"],
            "remote": remote,
            "rel_path": "docker/bifrost",
            "head": "deadbee",
            "branch": "main",
        },
    }


def containers_frame(seq, containers):
    return json.dumps(
        {"t": "containers_full", "seq": seq, "ts": int(time.time()), "containers": containers}
    )


def control_hello():
    frame = json.loads(hello_frame())
    frame["caps"] = ["system", "docker", "docker.control"]
    return json.dumps(frame)


def action_result(seq, rpc_id, ok, result=None, error=""):
    return json.dumps(
        {
            "t": "action_result",
            "seq": seq,
            "ts": int(time.time()),
            "id": rpc_id,
            "ok": ok,
            "result": result,
            "error": error,
        }
    )


def action_of(client, action_id, status):
    data = client.get(f"/api/v1/actions/{action_id}").json()
    return data if data["status"] == status else None


def test_docker_card_has_git_and_drift(client, gitops):
    facade, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        json.loads(ws.receive_text())
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        card = client.get("/api/v1/containers").json()[0]
        assert card["clone"]["tracked"] is True
        assert card["git"]["file"] == "docker/bifrost/docker-compose.hub.yml"
        assert card["git"]["image"] == "ghcr.io/zurdi15/bifrost-hub:0.33.1"
        # running 0.33.1, repo says 0.33.1 → no drift yet
        assert card["drift"] is None


def test_untracked_clone_has_no_git(client, gitops):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        json.loads(ws.receive_text())
        ws.send_text(containers_frame(1, [compose_container("git@github.com:someone/else.git")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        card = client.get("/api/v1/containers").json()[0]
        assert card["git"] is None
        assert card["clone"]["tracked"] is False


def test_image_set_commits_and_deploys(client, gitops):
    facade, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        target = f"docker:{node_uuid}:bifrost-hub"

        response = client.post(
            "/api/v1/actions",
            json={
                "kind": "gitops.image.set",
                "target": target,
                "params": {"image": "ghcr.io/zurdi15/bifrost-hub:0.34.0"},
            },
            headers=OP,
        )
        assert response.status_code == 202, response.text
        action_id = response.json()["id"]
        assert response.json()["label"] == "update bifrost-hub → 0.34.0"

        # The commit + push happen before the deploy frame is sent.
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "compose.deploy"
        assert frame["params"]["service"] == "bifrost-hub"
        assert frame["params"]["working_dir"] == "/srv/ginnungagap/docker/bifrost"
        # Origin already has the bump.
        pushed = subprocess.run(
            ["git", "show", "main:docker/bifrost/docker-compose.hub.yml"],
            cwd=origin,
            capture_output=True,
            text=True,
        ).stdout
        assert "bifrost-hub:0.34.0" in pushed

        ws.send_text(action_result(2, frame["id"], True, {"exit_code": 0, "head": "abc"}))
        done = wait_for(lambda: action_of(client, action_id, "succeeded"))
        assert done["result"]["commit"]
        assert done["result"]["new"] == "ghcr.io/zurdi15/bifrost-hub:0.34.0"

        commits = client.get("/api/v1/gitops/commits", params={"target": target}).json()
        assert len(commits) == 1 and commits[0]["kind"] == "image.set"
        events = wait_for(
            lambda: client.get("/api/v1/events", params={"kind": "gitops.commit"}).json() or None
        )
        assert events[0]["payload"]["target"] == target

        # Revert it → a new commit restoring 0.33.1, then another deploy.
        revert = client.post(
            "/api/v1/actions",
            json={
                "kind": "gitops.revert",
                "target": target,
                "params": {"commit": commits[0]["sha"]},
            },
            headers=OP,
        )
        assert revert.status_code == 202, revert.text
        deploy_frame = json.loads(ws.receive_text())
        assert deploy_frame["kind"] == "compose.deploy"
        ws.send_text(action_result(3, deploy_frame["id"], True, {"exit_code": 0}))
        wait_for(lambda: action_of(client, revert.json()["id"], "succeeded"))
        restored = subprocess.run(
            ["git", "show", "main:docker/bifrost/docker-compose.hub.yml"],
            cwd=origin,
            capture_output=True,
            text=True,
        ).stdout
        assert "bifrost-hub:0.33.1" in restored


def test_recreate_refused_for_compose_container(client, gitops):
    _, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        response = client.post(
            "/api/v1/actions",
            json={"kind": "docker.recreate", "target": f"docker:{node_uuid}:bifrost-hub"},
            headers=OP,
        )
        assert response.status_code == 409
        assert "managed by compose" in response.json()["detail"]


def test_recreate_accepted_for_plain_container(client, gitops):
    plain = {
        "container_id": "p1",
        "name": "pihole",
        "image": "pihole/pihole:2024.07",
        "state": "running",
        "health": "",
        "ports": [],
        "labels": {},
        "started_at": 1,
    }
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [plain]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        response = client.post(
            "/api/v1/actions",
            json={
                "kind": "docker.recreate",
                "target": f"docker:{node_uuid}:pihole",
                "params": {"image": "pihole/pihole:2024.08"},
            },
            headers=OP,
        )
        assert response.status_code == 202, response.text
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "docker.recreate"
        assert frame["params"]["image"] == "pihole/pihole:2024.08"


class ArgoCluster:
    """A cluster with ArgoCD: one Application for romm. Its synced revision
    follows the repo once a refresh/sync has run — so wait_synced converges
    deterministically the moment the commit lands, no polling race."""

    def __init__(self, origin):
        self._origin = origin
        self.refreshed = False
        self.applied = False  # a refresh or sync pulled the repo HEAD
        self.patches: list[dict] = []

    def _origin_head(self) -> str:
        return subprocess.run(
            ["git", "rev-parse", "main"], cwd=self._origin, capture_output=True, text=True
        ).stdout.strip()

    @property
    def synced_revision(self) -> str:
        # Before an apply: the seed commit. After: whatever the repo is at.
        return self._origin_head() if self.applied else "seed000"

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path.endswith("/applications") and request.method == "GET":
            return httpx.Response(200, json={"items": [self._app()]})
        if path.endswith("/applications/romm"):
            if request.method == "PATCH":
                self.patches.append(body)
                if "annotations" in body.get("metadata", {}):
                    self.refreshed = True
                    self.applied = True
                if "operation" in body:
                    self.applied = True
                return httpx.Response(200, json=self._app())
            return httpx.Response(200, json=self._app())
        # Inventory endpoints the sync loop hits — empty is fine.
        if path == "/apis/apps/v1/deployments":
            return httpx.Response(200, json={"items": [self._deployment()]})
        if (
            path.endswith("/deployments")
            or path.endswith("/daemonsets")
            or path.endswith("/statefulsets")
            or path.endswith("/pods")
            or path.endswith("/services")
            or path.endswith("/ingresses")
            or path.endswith("/cronjobs")
            or path.endswith("/jobs")
        ):
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404, json={"message": f"no route {path}"})

    def _deployment(self):
        return {
            "metadata": {"namespace": "apps", "name": "romm"},
            "spec": {
                "replicas": 1,
                "template": {
                    "spec": {"containers": [{"name": "romm", "image": "rommapp/romm:5.2.0"}]}
                },
            },
            "status": {"readyReplicas": 1},
        }

    def _app(self):
        return {
            "metadata": {"namespace": "argocd", "name": "romm"},
            "spec": {"source": {"path": "k8s/apps/romm", "repoURL": "x", "targetRevision": "main"}},
            "status": {
                "sync": {"status": "Synced", "revision": self.synced_revision},
                "health": {"status": "Healthy"},
                "operationState": {"phase": "Succeeded"},
            },
        }


@pytest.fixture
def argo_cluster(client, gitops, monkeypatch):
    from app.bus import EventBus
    from app.db import session_scope
    from app.k8s import argo, ops
    from app.k8s.watcher import sync_cluster_once
    from app.models import K8sCluster

    facade, origin = gitops
    api = ArgoCluster(origin)
    monkeypatch.setattr(ops, "transport", httpx.MockTransport(api.handler))
    monkeypatch.setattr(argo, "POLL_INTERVAL_S", 0.01)
    with session_scope() as session:
        row = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(row)
        session.flush()
        cluster_id = row.id
    client.portal.call(sync_cluster_once, cluster_id, ops.client_for(cluster_id), EventBus())
    return cluster_id, api, facade, origin


def test_k8s_card_has_argo_and_git(client, argo_cluster):
    cluster_id, api, facade, origin = argo_cluster
    card = next(
        c
        for c in client.get("/api/v1/snapshot").json()["service_cards"]
        if c["name"] == "romm" and c["source"] == "k8s"
    )
    assert card["argo"]["name"] == "romm"
    assert card["argo"]["health"] == "Healthy"
    assert card["git"]["file"] == "k8s/apps/romm/deployment.yaml"
    assert card["git"]["argo"] == "romm"


def test_k8s_image_set_edits_manifest_and_waits(client, argo_cluster):
    cluster_id, api, facade, origin = argo_cluster
    target = f"k8s:{cluster_id}:deployment:apps:romm"
    response = client.post(
        "/api/v1/actions",
        json={
            "kind": "gitops.image.set",
            "target": target,
            "params": {"image": "rommapp/romm:5.3.1"},
        },
        headers=OP,
    )
    assert response.status_code == 202, response.text
    action_id = response.json()["id"]
    done = wait_for(lambda: action_of(client, action_id, "succeeded"), timeout=10)
    assert api.refreshed is True
    assert done["result"]["new"] == "rommapp/romm:5.3.1"
    manifest = subprocess.run(
        ["git", "show", "main:k8s/apps/romm/deployment.yaml"],
        cwd=origin,
        capture_output=True,
        text=True,
    ).stdout
    assert "rommapp/romm:5.3.1" in manifest


def test_argo_refresh_and_sync(client, argo_cluster):
    cluster_id, api, facade, origin = argo_cluster
    target = f"k8s:{cluster_id}:deployment:apps:romm"
    refresh = client.post(
        "/api/v1/actions",
        json={"kind": "argo.refresh", "target": target, "params": {"hard": True}},
        headers=OP,
    )
    assert refresh.status_code == 202, refresh.text
    wait_for(lambda: action_of(client, refresh.json()["id"], "succeeded"))
    assert api.refreshed is True
    assert api.patches[0]["metadata"]["annotations"]["argocd.argoproj.io/refresh"] == "hard"

    sync = client.post("/api/v1/actions", json={"kind": "argo.sync", "target": target}, headers=OP)
    assert sync.status_code == 202, sync.text
    wait_for(lambda: action_of(client, sync.json()["id"], "succeeded"))
    assert any("operation" in p for p in api.patches)
