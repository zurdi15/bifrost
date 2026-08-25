import json
import subprocess

import httpx
import pytest

from app.gitops import sops
from tests.conftest import agent_headers
from tests.test_containers import wait_for
from tests.test_gitops_actions import (  # noqa: F401 — fixtures
    OP,
    ArgoCluster,
    action_of,
    action_result,
    compose_container,
    containers_frame,
    control_hello,
    gitops,
    gitops_origin,
)


def _git(*args, cwd):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


def _show(origin, path):
    done = subprocess.run(
        ["git", "show", f"main:{path}"], cwd=origin, capture_output=True, text=True
    )
    return done.stdout if done.returncode == 0 else None


def seed(origin, tmp_path, files: dict[str, str]):
    """Commit extra files to the bare origin the way a person would."""
    work = tmp_path / "seed-more"
    if not work.exists():
        _git("git", "clone", "--quiet", str(origin), str(work), cwd=tmp_path)
        _git("git", "config", "user.email", "s@t", cwd=work)
        _git("git", "config", "user.name", "s", cwd=work)
    else:
        _git("git", "pull", "--quiet", "--ff-only", cwd=work)
    for rel, content in files.items():
        path = work / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    _git("git", "add", "-A", cwd=work)
    _git("git", "commit", "-q", "-m", "seed more", cwd=work)
    _git("git", "push", "-q", "origin", "main", cwd=work)


class ScaffoldCluster(ArgoCluster):
    """ArgoCD as the root app would drive it: an Application exists exactly
    while its file is in the repo, and reports the repo head as synced."""

    def _has_app(self, name: str) -> bool:
        return (
            _show(self._origin, f"k8s/admin/argocd/applications/apps/{name}.yaml") is not None
            or name == "romm"
        )

    def _named_app(self, name: str) -> dict:
        return {
            "metadata": {"namespace": "argocd", "name": name},
            "spec": {"source": {"path": f"k8s/apps/{name}", "targetRevision": "main"}},
            "status": {
                "sync": {"status": "Synced", "revision": self._origin_head()},
                "health": {"status": "Healthy"},
                "operationState": {"phase": "Succeeded"},
            },
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/applications/" in path:
            name = path.rsplit("/", 1)[1]
            if not self._has_app(name):
                return httpx.Response(404, json={"message": "not found"})
            if request.method == "PATCH":
                body = json.loads(request.content or b"{}")
                self.patches.append(body)
                self.applied = True
                if "annotations" in body.get("metadata", {}):
                    self.refreshed = True
            return httpx.Response(200, json=self._named_app(name))
        if path.startswith("/apis/apps/v1/namespaces/apps/deployments/"):
            name = path.rsplit("/", 1)[1]
            deployment = self._deployment()
            deployment["metadata"]["name"] = name
            deployment["spec"]["selector"] = {"matchLabels": {"app": name}}
            return httpx.Response(200, json=deployment)
        if path == "/api/v1/namespaces/apps/pods":
            return httpx.Response(200, json={"items": []})
        return super().handler(request)


@pytest.fixture
def cluster(client, gitops, monkeypatch):  # noqa: F811
    from app.bus import EventBus
    from app.db import session_scope
    from app.k8s import argo, ops
    from app.k8s.watcher import sync_cluster_once
    from app.models import K8sCluster

    facade, origin = gitops
    api = ScaffoldCluster(origin)
    monkeypatch.setattr(ops, "transport", httpx.MockTransport(api.handler))
    monkeypatch.setattr(argo, "POLL_INTERVAL_S", 0.01)
    with session_scope() as session:
        row = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(row)
        session.flush()
        cluster_id = row.id
    client.portal.call(sync_cluster_once, cluster_id, ops.client_for(cluster_id), EventBus())
    return cluster_id, api, facade, origin


def paperless_spec(cluster_id, **overrides):
    body = {
        "kind": "k8s",
        "cluster_id": cluster_id,
        "namespace": "apps",
        "name": "paperless",
        "image": "ghcr.io/paperless-ngx/paperless-ngx:2.14.7",
        "port": 8000,
        "host": "paperless.example.net",
        "volumes": [{"name": "data", "mount": "/usr/src/paperless/data"}],
        "env": {"PAPERLESS_URL": "https://paperless.example.net"},
        "resources": "S",
        "meta": {"group": "apps"},
    }
    body.update(overrides)
    return body


def created_result(client, action_id):
    return client.get(f"/api/v1/actions/{action_id}").json()["result"]


def submit(client, kind, target, params, expect=202):
    response = client.post(
        "/api/v1/actions", json={"kind": kind, "target": target, "params": params}, headers=OP
    )
    assert response.status_code == expect, response.text
    return response.json()


def test_preview_endpoint_is_gated_and_validates(client, cluster):
    cluster_id, api, facade, origin = cluster
    spec = paperless_spec(cluster_id)
    assert client.post("/api/v1/gitops/scaffold/preview", json=spec).status_code == 403
    response = client.post("/api/v1/gitops/scaffold/preview", json=spec, headers=OP)
    assert response.status_code == 200, response.text
    assert "k8s/apps/paperless/deployment.yaml" in response.json()["files"]
    existing = client.post(
        "/api/v1/gitops/scaffold/preview", json={**spec, "name": "romm"}, headers=OP
    )
    assert existing.status_code == 422 and "already exists" in existing.json()["detail"]


def test_app_create_and_remove_k8s(client, cluster):
    cluster_id, api, facade, origin = cluster
    target = f"k8s:{cluster_id}:deployment:apps:paperless"
    spec = paperless_spec(cluster_id)

    submit(client, "gitops.app.create", f"k8s:{cluster_id}:deployment:apps:other", spec, 422)
    action = submit(client, "gitops.app.create", target, spec)
    assert action["label"] == "add paperless"
    done = wait_for(lambda: action_of(client, action["id"], "succeeded"), timeout=15)
    assert sorted(done["result"]["files"]) == [
        "k8s/admin/argocd/applications/apps/paperless.yaml",
        "k8s/apps/paperless/configmap.yaml",
        "k8s/apps/paperless/deployment.yaml",
        "k8s/apps/paperless/ingress.yaml",
        "k8s/apps/paperless/kustomization.yaml",
        "k8s/apps/paperless/service.yaml",
    ]
    assert done["result"]["deploy"]["health"] == "Healthy"
    assert "paperless-ngx:2.14.7" in _show(origin, "k8s/apps/paperless/deployment.yaml")
    log = _git("git", "log", "--format=%s", "-n", "1", cwd=origin).strip()
    assert log == "feat(apps): add paperless"
    commits = client.get("/api/v1/gitops/commits", params={"target": target}).json()
    assert commits[0]["kind"] == "app.create"

    # The new app is a card the mapper can place, and its config shows.
    config = client.get("/api/v1/gitops/config", params={"target": target}).json()
    assert config["configmap"]["data"] == {"PAPERLESS_URL": "https://paperless.example.net"}
    assert config["secret"] is None

    removal = submit(client, "gitops.app.remove", target, {})
    assert removal["label"] == "remove paperless"
    done = wait_for(lambda: action_of(client, removal["id"], "succeeded"), timeout=15)
    assert "k8s/admin/argocd/applications/apps/paperless.yaml" in done["result"]["files"]
    assert _show(origin, "k8s/apps/paperless/deployment.yaml") is None
    assert _show(origin, "k8s/admin/argocd/applications/apps/paperless.yaml") is None
    assert _git("git", "log", "--format=%s", "-n", "1", cwd=origin).strip() == (
        "chore(apps): remove paperless"
    )


def test_scale_edits_replicas(client, cluster):
    cluster_id, api, facade, origin = cluster
    target = f"k8s:{cluster_id}:deployment:apps:romm"
    submit(client, "k8s.scale", target, {"replicas": -1}, 422)
    submit(client, "k8s.scale", f"k8s:{cluster_id}:daemonset:apps:romm", {"replicas": 1}, 422)
    action = submit(client, "k8s.scale", target, {"replicas": 0})
    assert action["label"] == "scale romm to 0"
    done = wait_for(lambda: action_of(client, action["id"], "succeeded"), timeout=15)
    assert done["result"]["replicas"] == 0
    manifest = _show(origin, "k8s/apps/romm/deployment.yaml")
    assert "spec:\n  replicas: 0\n  template:" in manifest
    assert api.refreshed is True
    assert _git("git", "log", "--format=%s", "-n", "1", cwd=origin).strip() == (
        "chore(romm): scale romm to 0"
    )


def test_cronjob_suspend_inserts_and_flips(client, cluster, tmp_path):
    cluster_id, api, facade, origin = cluster
    seed(
        origin,
        tmp_path,
        {
            "k8s/admin/backup/cronjob.yaml": (
                "apiVersion: batch/v1\nkind: CronJob\nmetadata:\n  name: volume-backup\n"
                '  namespace: admin\nspec:\n  schedule: "0 3 * * *"\n  jobTemplate:\n'
                "    spec:\n      template:\n        spec:\n          containers:\n"
                "          - name: backup\n            image: alpine/k8s:1.32.3\n"
            )
        },
    )
    client.portal.call(facade.fetch)
    target = f"k8s:{cluster_id}:cronjob:admin:volume-backup"
    submit(client, "k8s.cronjob.suspend", target, {"suspended": "yes"}, 422)
    action = submit(client, "k8s.cronjob.suspend", target, {"suspended": True})
    assert action["label"] == "suspend volume-backup"
    wait_for(lambda: action_of(client, action["id"], "succeeded"), timeout=15)
    manifest = _show(origin, "k8s/admin/backup/cronjob.yaml")
    assert "spec:\n  suspend: true\n  schedule:" in manifest
    resume = submit(client, "k8s.cronjob.suspend", target, {"suspended": False})
    assert resume["label"] == "resume volume-backup"
    wait_for(lambda: action_of(client, resume["id"], "succeeded"), timeout=15)
    assert "  suspend: false\n" in _show(origin, "k8s/admin/backup/cronjob.yaml")


def test_config_set_edits_and_creates_configmaps(client, cluster, tmp_path):
    cluster_id, api, facade, origin = cluster
    seed(
        origin,
        tmp_path,
        {
            "k8s/apps/romm/configmap.yaml": (
                "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: romm-config\n"
                '  namespace: apps\ndata:\n  DB_HOST: "romm-db"\n  OLD: "1"\n'
            ),
            "k8s/apps/romm/kustomization.yaml": (
                "resources:\n  - configmap.yaml\n  - deployment.yaml\n"
            ),
            "k8s/apps/kavita/deployment.yaml": (
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: kavita\n"
                "  namespace: apps\nspec:\n  template:\n    spec:\n      containers:\n"
                "      - name: kavita\n        image: kizaing/kavita:0.8.0\n"
            ),
            "k8s/apps/kavita/kustomization.yaml": "resources:\n  - deployment.yaml\n",
        },
    )
    client.portal.call(facade.fetch)
    target = f"k8s:{cluster_id}:deployment:apps:romm"
    before = client.get("/api/v1/gitops/config", params={"target": target}).json()
    assert before["configmap"] == {
        "file": "k8s/apps/romm/configmap.yaml",
        "name": "romm-config",
        "data": {"DB_HOST": "romm-db", "OLD": "1"},
    }
    submit(client, "gitops.config.set", target, {"data": {}}, 422)
    submit(client, "gitops.config.set", target, {"data": {"bad key": "x"}}, 422)
    action = submit(
        client,
        "gitops.config.set",
        target,
        {"data": {"DB_HOST": "db2", "OLD": None, "NEW": "yes", "PORT": 8080}},
    )
    assert action["label"] == "configure romm"
    done = wait_for(lambda: action_of(client, action["id"], "succeeded"), timeout=15)
    assert done["result"]["keys"] == ["DB_HOST", "NEW", "OLD", "PORT"]
    assert _show(origin, "k8s/apps/romm/configmap.yaml").endswith(
        'data:\n  DB_HOST: "db2"\n  NEW: "yes"\n  PORT: "8080"\n'
    )
    # restart=true walked the deployment's pods (none in the mock).
    log = client.get(f"/api/v1/actions/{action['id']}/log").text
    assert "deployment/romm: 0 pod(s)" in log

    kavita = f"k8s:{cluster_id}:deployment:apps:kavita"
    created = submit(client, "gitops.config.set", kavita, {"data": {"TZ": "Europe/Madrid"}})
    wait_for(lambda: action_of(client, created["id"], "succeeded"), timeout=15)
    assert _show(origin, "k8s/apps/kavita/configmap.yaml").endswith(
        'data:\n  TZ: "Europe/Madrid"\n'
    )
    assert _show(origin, "k8s/apps/kavita/kustomization.yaml") == (
        "resources:\n  - deployment.yaml\n  - configmap.yaml\n"
    )
    # …and the Deployment now reads it.
    deployment = _show(origin, "k8s/apps/kavita/deployment.yaml")
    assert (
        "        image: kizaing/kavita:0.8.0\n        envFrom:\n"
        "        - configMapRef:\n            name: kavita-config\n"
    ) in deployment
    assert sorted(created_result(client, created["id"])["files"]) == [
        "k8s/apps/kavita/configmap.yaml",
        "k8s/apps/kavita/deployment.yaml",
        "k8s/apps/kavita/kustomization.yaml",
    ]
    # The config endpoint is a read: no operator header needed.
    assert client.get("/api/v1/gitops/config", params={"target": kavita}).status_code == 200


def test_secret_set_needs_sops(client, cluster, monkeypatch):
    cluster_id, api, facade, origin = cluster
    target = f"k8s:{cluster_id}:deployment:apps:romm"
    monkeypatch.setattr(sops, "binary", None)
    monkeypatch.setattr("shutil.which", lambda _name: None)
    response = client.post(
        "/api/v1/actions",
        json={"kind": "gitops.secret.set", "target": target, "params": {"data": {"K": "v"}}},
        headers=OP,
    )
    assert response.status_code == 409 and "sops" in response.json()["detail"]
    # "Installed" but no .sops.yaml rule for the app.
    monkeypatch.setattr(sops, "binary", "/usr/bin/true")
    response = client.post(
        "/api/v1/actions",
        json={"kind": "gitops.secret.set", "target": target, "params": {"data": {"K": "v"}}},
        headers=OP,
    )
    assert response.status_code == 404 and ".sops.yaml" in response.json()["detail"]


@pytest.mark.skipif(not sops.available(), reason="sops not installed")
def test_secret_set_encrypts(client, cluster, tmp_path):
    cluster_id, api, facade, origin = cluster
    seed(
        origin,
        tmp_path,
        {
            ".sops.yaml": (
                "creation_rules:\n  - path_regex: k8s/.*secret.*\\.yaml$\n"
                "    age: age1zvkyg2lqz6hjmdlvw2v5m2h3d3m2tf6nqn4utsq3gr0h93xz03t2sy0w5cn\n"
            ),
            "k8s/apps/romm/kustomization.yaml": "resources:\n  - deployment.yaml\n",
        },
    )
    client.portal.call(facade.fetch)
    target = f"k8s:{cluster_id}:deployment:apps:romm"
    action = submit(client, "gitops.secret.set", target, {"data": {"DB_PASSWD": "hunter2"}})
    done = wait_for(lambda: action_of(client, action["id"], "succeeded"), timeout=30)
    assert done["result"]["keys"] == ["DB_PASSWD"]
    encrypted = _show(origin, "k8s/apps/romm/secret.yaml")
    assert "hunter2" not in encrypted and "ENC[" in encrypted
    assert _show(origin, "k8s/apps/romm/secret-generator.yaml")
    assert "generators:\n  - secret-generator.yaml" in _show(
        origin, "k8s/apps/romm/kustomization.yaml"
    )
    config = client.get("/api/v1/gitops/config", params={"target": target}).json()
    assert config["secret"]["keys"] == ["DB_PASSWD"]


def test_docker_app_create_and_remove(client, gitops):  # noqa: F811
    facade, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)

        spec = {
            "kind": "docker",
            "node_uuid": node_uuid,
            "project_dir": "docker/paperless",
            "name": "paperless",
            "image": "ghcr.io/paperless-ngx/paperless-ngx:2.14.7",
            "port": 8000,
            "env": {"TZ": "Europe/Madrid"},
        }
        action = submit(client, "gitops.app.create", f"docker:{node_uuid}:paperless", spec)
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "compose.deploy"
        assert frame["params"]["working_dir"] == "/srv/ginnungagap/docker/paperless"
        assert frame["params"]["config_files"] == [
            "/srv/ginnungagap/docker/paperless/docker-compose.yml"
        ]
        assert "service" not in frame["params"] and frame["params"]["pull"] is True
        assert "paperless-ngx:2.14.7" in _show(origin, "docker/paperless/docker-compose.yml")
        ws.send_text(action_result(2, frame["id"], True, {"exit_code": 0, "head": "abc"}))
        done = wait_for(lambda: action_of(client, action["id"], "succeeded"), timeout=15)
        assert done["result"]["files"] == ["docker/paperless/docker-compose.yml"]

        removal = submit(client, "gitops.app.remove", f"docker:{node_uuid}:bifrost-hub", {})
        assert removal["label"] == "remove bifrost-hub"
        stop = json.loads(ws.receive_text())
        assert stop["kind"] == "docker.stop" and stop["params"]["container_id"] == "hub123"
        ws.send_text(action_result(3, stop["id"], True, {}))
        remove = json.loads(ws.receive_text())
        assert remove["kind"] == "docker.remove" and remove["params"]["container_id"] == "hub123"
        ws.send_text(action_result(4, remove["id"], True, {}))
        deploy = json.loads(ws.receive_text())
        assert deploy["kind"] == "compose.deploy" and "service" not in deploy["params"]
        ws.send_text(action_result(5, deploy["id"], True, {"exit_code": 0}))
        wait_for(lambda: action_of(client, removal["id"], "succeeded"), timeout=15)
        assert _show(origin, "docker/bifrost/docker-compose.hub.yml") == "services: {}\n"


def test_docker_app_create_needs_a_tracked_clone(client, gitops):  # noqa: F811
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container("git@github.com:someone/else.git")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        response = client.post(
            "/api/v1/actions",
            json={
                "kind": "gitops.app.create",
                "target": f"docker:{node_uuid}:paperless",
                "params": {
                    "kind": "docker",
                    "node_uuid": node_uuid,
                    "project_dir": "docker/paperless",
                    "name": "paperless",
                    "image": "x/y:1",
                },
            },
            headers=OP,
        )
        assert response.status_code == 409
        assert "no tracked compose project" in response.json()["detail"]
