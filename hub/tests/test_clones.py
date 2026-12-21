"""F13: clone health, requested_by, the rollback offer."""

import itertools
import json
import subprocess

from app.gitops import clones as clone_health
from tests.conftest import agent_headers
from tests.test_containers import wait_for
from tests.test_gitops_actions import (
    OP,
    action_of,
    action_result,
    compose_container,
    containers_frame,
    control_hello,
    gitops,  # noqa: F401 — fixture
    gitops_origin,  # noqa: F401 — fixture
)


def _repo_output(node_uuid, dirty: bool, head: str | None = None):
    return {
        "dirty": dirty,
        "changes": [" M docker/caddy/Caddyfile"] if dirty else [],
        "head": head,
        "branch": "main",
    }


def test_clone_health_polls_tracked_projects_and_announces_transitions(client, gitops):  # noqa: F811
    facade, origin = gitops
    origin_head = subprocess.run(
        ["git", "rev-parse", "main"], cwd=origin, capture_output=True, text=True
    ).stdout.strip()
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        container = compose_container(f"file://{origin}")
        container["compose"]["head"] = origin_head
        ws.send_text(containers_frame(1, [container]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)

        health = client.app.state.clones
        seq = itertools.count(10)

        def poll(reply):
            # The poll sends host.repo through the agent socket; answer it
            # (with a fresh seq — the hub drops replayed frames).
            import threading

            def answer():
                frame = json.loads(ws.receive_text())
                assert frame["kind"] == "host.repo"
                assert frame["params"]["working_dir"] == "/srv/ginnungagap/docker/bifrost"
                ws.send_text(action_result(next(seq), frame["id"], True, reply))

            thread = threading.Thread(target=answer)
            thread.start()
            client.portal.call(health.poll_once)
            thread.join(timeout=5)

        # Clean and at origin's head: no event for a healthy first sight.
        poll(_repo_output(node_uuid, dirty=False, head=origin_head))
        listed = client.get("/api/v1/gitops/clones").json()
        assert len(listed) == 1
        assert listed[0]["dirty"] is False and listed[0]["behind"] == 0
        assert listed[0]["node_uuid"] == node_uuid
        assert client.get("/api/v1/events", params={"kind": "gitops.clone.dirty"}).json() == []

        # Hand edits on the host → dirty event (warning) + card fields.
        poll(_repo_output(node_uuid, dirty=True, head=origin_head))
        events = wait_for(
            lambda: (
                client.get("/api/v1/events", params={"kind": "gitops.clone.dirty"}).json() or None
            )
        )
        assert events[0]["severity"] == "warning"
        assert events[0]["payload"]["changes"] == 1
        assert events[0]["payload"]["project"] == "bifrost"
        card = client.get("/api/v1/containers").json()[0]
        assert card["clone"]["dirty"] is True
        assert card["clone"]["changes"] == 1
        assert card["clone"]["checked_at"]

        # Same state again → no second event; clean again → one clean event.
        poll(_repo_output(node_uuid, dirty=True, head=origin_head))
        assert len(client.get("/api/v1/events", params={"kind": "gitops.clone.dirty"}).json()) == 1
        poll(_repo_output(node_uuid, dirty=False, head=origin_head))
        wait_for(
            lambda: (
                client.get("/api/v1/events", params={"kind": "gitops.clone.clean"}).json() or None
            )
        )


def test_clone_health_skips_nodes_without_control(client, gitops):  # noqa: F811
    _, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        hello = json.loads(control_hello())
        hello["caps"] = ["system", "docker"]
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        client.portal.call(client.app.state.clones.poll_once)
        assert client.get("/api/v1/gitops/clones").json() == []
        assert clone_health.tracked_projects()[0]["project"] == "bifrost"


def test_requested_by_is_kept_and_published(client, gitops):  # noqa: F811
    _, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        response = client.post(
            "/api/v1/actions",
            json={
                "kind": "docker.restart",
                "target": f"docker:{node_uuid}:bifrost-hub",
                "params": {"requested_by": "cli:zurdi"},
            },
            headers=OP,
        )
        assert response.status_code == 202, response.text
        assert response.json()["requested_by"] == "service:tests · cli:zurdi"
        frame = json.loads(ws.receive_text())
        ws.send_text(action_result(2, frame["id"], True, {}))
        wait_for(lambda: action_of(client, response.json()["id"], "succeeded"))
        events = wait_for(
            lambda: client.get("/api/v1/events", params={"kind": "action.finished"}).json() or None
        )
        assert events[0]["payload"]["requested_by"] == "service:tests · cli:zurdi"


def test_failed_deploy_after_image_set_offers_rollback(client, gitops):  # noqa: F811
    _, origin = gitops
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
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "compose.deploy"
        ws.send_text(action_result(2, frame["id"], False, None, "working tree has local changes"))
        failed = wait_for(lambda: action_of(client, response.json()["id"], "failed"))
        assert "local changes" in failed["error"]
        sha = failed["result"]["commit"]
        assert failed["result"]["rollback"] == {"commit": sha, "revert_kind": "gitops.revert"}
        # The rollback the tray offers is accepted for this target.
        revert = client.post(
            "/api/v1/actions",
            json={"kind": "gitops.revert", "target": target, "params": {"commit": sha}},
            headers=OP,
        )
        assert revert.status_code == 202, revert.text
        deploy = json.loads(ws.receive_text())
        ws.send_text(action_result(3, deploy["id"], True, {"exit_code": 0}))
        wait_for(lambda: action_of(client, revert.json()["id"], "succeeded"))


def test_one_clone_with_several_projects_is_asked_and_announced_once(client, gitops):  # noqa: F811
    """2026-12-21: two commits on the GitOps repo brought five «clone behind»,
    one per compose project, for two clones (one per node)."""
    _, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        hub = compose_container(f"file://{origin}")
        alloy = compose_container(f"file://{origin}")
        alloy["container_id"], alloy["name"] = "alloy123", "alloy"
        alloy["compose"].update(
            project="alloy",
            service="alloy",
            working_dir="/srv/ginnungagap/docker/alloy",
            config_files=["/srv/ginnungagap/docker/alloy/docker-compose.yml"],
            rel_path="docker/alloy",
        )
        ws.send_text(containers_frame(1, [hub, alloy]))
        wait_for(lambda: len(client.get("/api/v1/containers").json()) == 2 or None)
        assert {p["root"] for p in clone_health.tracked_projects()} == {"/srv/ginnungagap"}

        health = client.app.state.clones
        seq = itertools.count(10)
        asked = []

        def poll(reply):
            import threading

            def answer():
                frame = json.loads(ws.receive_text())
                asked.append(frame["params"]["working_dir"])
                ws.send_text(action_result(next(seq), frame["id"], True, reply))

            thread = threading.Thread(target=answer)
            thread.start()
            client.portal.call(health.poll_once)
            thread.join(timeout=5)

        poll(_repo_output(node_uuid, dirty=False, head="deadbee"))
        poll(_repo_output(node_uuid, dirty=True, head="deadbee"))
        assert len(asked) == 2  # one question per poll, not one per project

        events = wait_for(
            lambda: (
                client.get("/api/v1/events", params={"kind": "gitops.clone.dirty"}).json() or None
            )
        )
        assert len(events) == 1
        assert events[0]["payload"]["projects"] == ["alloy", "bifrost"]
        assert events[0]["payload"]["working_dir"] == "/srv/ginnungagap"
        # Both cards and both rows of the list carry the clone's answer.
        assert all(c["clone"]["dirty"] is True for c in client.get("/api/v1/containers").json())
        listed = client.get("/api/v1/gitops/clones").json()
        assert sorted(row["project"] for row in listed) == ["alloy", "bifrost"]
        assert all(row["dirty"] is True for row in listed)
