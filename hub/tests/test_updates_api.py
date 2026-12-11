import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from app.registry import sweep
from tests.conftest import agent_headers
from tests.test_containers import wait_for
from tests.test_gitops_actions import (  # noqa: F401 — fixtures
    OP,
    action_of,
    action_result,
    argo_cluster,
    compose_container,
    containers_frame,
    control_hello,
    gitops,
    gitops_origin,
)


def _show(origin, path):
    return subprocess.run(
        ["git", "show", f"main:{path}"], cwd=origin, capture_output=True, text=True
    ).stdout


def test_apply_makes_one_commit_and_deploys_everything(client, argo_cluster):  # noqa: F811
    cluster_id, api, facade, origin = argo_cluster
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        docker_target = f"docker:{node_uuid}:bifrost-hub"
        k8s_target = f"k8s:{cluster_id}:deployment:apps:romm"

        listing = {e["target"]: e for e in client.get("/api/v1/updates").json()}
        assert listing[docker_target]["git"] is True
        assert listing[k8s_target]["git"] is True

        # Refused: a different repository, and an item with no Git location.
        bad = client.post(
            "/api/v1/updates/apply",
            json={"items": [{"target": docker_target, "image": "ghcr.io/other/thing:1.0"}]},
            headers=OP,
        )
        assert bad.status_code == 422 and "not the image this service runs" in bad.json()["detail"]
        assert (
            client.post("/api/v1/updates/apply", json={"items": []}, headers=OP).status_code == 422
        )

        response = client.post(
            "/api/v1/updates/apply",
            json={
                "items": [
                    {"target": docker_target, "image": "ghcr.io/zurdi15/bifrost-hub:0.34.0"},
                    {"target": k8s_target, "image": "rommapp/romm:5.3.1"},
                ]
            },
            headers=OP,
        )
        assert response.status_code == 202, response.text
        action = response.json()
        assert action["label"] == "update 2 services"
        assert action["target"] == "gitops:batch"

        # Argo follow-up runs first (mock converges at once); the deploy
        # frame for the compose project comes next.
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "compose.deploy"
        assert "service" not in frame["params"] and frame["params"]["pull"] is True
        assert api.refreshed is True
        # One commit touched both files.
        assert "bifrost-hub:0.34.0" in _show(origin, "docker/bifrost/docker-compose.hub.yml")
        assert "rommapp/romm:5.3.1" in _show(origin, "k8s/apps/romm/deployment.yaml")
        log = subprocess.run(
            ["git", "log", "--format=%s", "-n", "2"], cwd=origin, capture_output=True, text=True
        ).stdout.splitlines()
        assert log[0].startswith("chore(images): ") and log[1] == "seed"

        ws.send_text(action_result(2, frame["id"], True, {"exit_code": 0, "head": "abc"}))
        done = wait_for(lambda: action_of(client, action["id"], "succeeded"), timeout=10)
        assert [i["ok"] for i in done["result"]["items"]] == [True, True]
        assert "rollback" not in done["result"]
        commits = client.get("/api/v1/gitops/commits", params={"target": "gitops:batch"}).json()
        assert len(commits) == 1 and commits[0]["kind"] == "update"
        assert sorted(commits[0]["files"]) == [
            "docker/bifrost/docker-compose.hub.yml",
            "k8s/apps/romm/deployment.yaml",
        ]


def test_failed_deploy_keeps_the_commit_and_offers_rollback(client, argo_cluster):  # noqa: F811
    cluster_id, api, facade, origin = argo_cluster
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        docker_target = f"docker:{node_uuid}:bifrost-hub"

        response = client.post(
            "/api/v1/updates/apply",
            json={
                "items": [{"target": docker_target, "image": "ghcr.io/zurdi15/bifrost-hub:0.34.0"}]
            },
            headers=OP,
        )
        assert response.status_code == 202, response.text
        assert response.json()["label"] == "update 1 service"
        frame = json.loads(ws.receive_text())
        ws.send_text(action_result(2, frame["id"], False, None, "helper exited 1"))
        failed = wait_for(lambda: action_of(client, response.json()["id"], "failed"), timeout=10)
        assert "helper exited 1" in failed["error"]
        sha = failed["result"]["commit"]
        assert failed["result"]["rollback"] == {"commit": sha, "revert_kind": "gitops.revert"}
        assert failed["result"]["items"][0]["ok"] is False
        assert "bifrost-hub:0.34.0" in _show(origin, "docker/bifrost/docker-compose.hub.yml")

        # Rolling back a batch: a revert commit, then the same follow-ups.
        revert = client.post(
            "/api/v1/actions",
            json={"kind": "gitops.revert", "target": "gitops:batch", "params": {"commit": sha}},
            headers=OP,
        )
        assert revert.status_code == 202, revert.text
        deploy = json.loads(ws.receive_text())
        assert deploy["kind"] == "compose.deploy"
        ws.send_text(action_result(3, deploy["id"], True, {"exit_code": 0}))
        done = wait_for(lambda: action_of(client, revert.json()["id"], "succeeded"), timeout=10)
        assert done["result"]["items"][0]["ok"] is True
        assert "bifrost-hub:0.33.1" in _show(origin, "docker/bifrost/docker-compose.hub.yml")


def test_sweep_endpoint_is_gated_and_runs(client, gitops, monkeypatch):  # noqa: F811
    calls = {"n": 0}

    async def fake_sweep(bus):
        calls["n"] += 1
        return {"checked": 0, "updates": 0}

    monkeypatch.setattr(sweep, "sweep_once", fake_sweep)
    assert client.post("/api/v1/updates/sweep").status_code == 403
    response = client.post("/api/v1/updates/sweep", headers=OP)
    assert response.status_code == 202 and response.json()["started"] is True
    wait_for(lambda: calls["n"] == 1 or None)


def test_sweep_covers_k8s_workloads(client, argo_cluster, monkeypatch):  # noqa: F811
    cluster_id, api, facade, origin = argo_cluster
    seen: list[str] = []

    def responder(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "hub.docker.com/v2/repositories/rommapp/romm/tags" in str(request.url):
            return httpx.Response(200, json={"results": [{"name": "5.2.0"}, {"name": "5.3.1"}]})
        return httpx.Response(404)

    monkeypatch.setattr(sweep, "transport", httpx.MockTransport(responder))
    client.portal.call(sweep.sweep_once, client.app.state.bus)
    card = next(
        c
        for c in client.get("/api/v1/snapshot").json()["service_cards"]
        if c["name"] == "romm" and c["source"] == "k8s"
    )
    assert (card["update"], card["update_kind"]) == ("5.3.1", "minor")
    entry = next(e for e in client.get("/api/v1/updates").json() if e["source"] == "k8s")
    assert entry["candidates"]["minor"] == "5.3.1"


def test_a_burst_of_listings_computes_once_and_leaves_the_pool_free(client, monkeypatch):
    from app.api import updates

    calls = []

    def slow_entries(session):
        session.connection()
        calls.append(1)
        time.sleep(0.2)
        return []

    monkeypatch.setattr(updates, "_entries", slow_entries)
    with ThreadPoolExecutor(max_workers=30) as pool:
        statuses = list(pool.map(lambda _: client.get("/api/v1/updates").status_code, range(30)))

    assert statuses == [200] * 30
    assert len(calls) == 1
