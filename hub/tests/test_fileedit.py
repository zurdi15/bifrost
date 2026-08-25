"""F14: the config editor's write — owner resolution, stale base, follow-up."""

import json
import subprocess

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

COMPOSE = "docker/bifrost/docker-compose.hub.yml"


def _origin_file(origin, path):
    return subprocess.run(
        ["git", "show", f"main:{path}"], cwd=origin, capture_output=True, text=True
    ).stdout


def test_file_read_carries_its_base_sha(client, gitops):  # noqa: F811
    response = client.get("/api/v1/gitops/file", params={"path": COMPOSE}, headers=OP)
    assert response.status_code == 200
    assert "bifrost-hub:0.33.1" in response.text
    history = client.get("/api/v1/gitops/history", params={"path": COMPOSE}).json()
    assert response.headers["X-Bifrost-Base-Sha"] == history[0]["sha"]


def test_edit_owned_by_a_compose_project_commits_and_deploys(client, gitops):  # noqa: F811
    _, origin = gitops
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_frame(1, [compose_container(f"file://{origin}")]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)

        base = client.get("/api/v1/gitops/file", params={"path": COMPOSE}, headers=OP)
        content = base.text + "    restart: unless-stopped\n"
        response = client.put(
            "/api/v1/gitops/file",
            json={
                "path": COMPOSE,
                "content": content,
                "base_sha": base.headers["X-Bifrost-Base-Sha"],
                "message": "chore(bifrost): restart policy",
            },
            headers=OP,
        )
        assert response.status_code == 202, response.text
        action = response.json()
        assert action["kind"] == "gitops.file.set"
        assert action["target"] == f"docker:{node_uuid}:bifrost-hub"
        assert action["label"] == f"edit {COMPOSE}"

        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "compose.deploy"
        assert "service" not in frame["params"]  # the whole project
        assert _origin_file(origin, COMPOSE) == content
        ws.send_text(action_result(2, frame["id"], True, {"exit_code": 0}))
        done = wait_for(lambda: action_of(client, action["id"], "succeeded"))
        assert done["result"]["file"] == COMPOSE
        commits = client.get("/api/v1/gitops/commits", params={"target": action["target"]}).json()
        assert commits[0]["message"] == "chore(bifrost): restart policy"
        assert commits[0]["kind"] == "file.set"

        # A second writer with the old base is refused with the current text.
        stale = client.put(
            "/api/v1/gitops/file",
            json={"path": COMPOSE, "content": "x", "base_sha": base.headers["X-Bifrost-Base-Sha"]},
            headers=OP,
        )
        assert stale.status_code == 409
        assert stale.json()["current"] == content
        assert stale.json()["sha"] == commits[0]["sha"]


def test_edit_without_an_owner_commits_and_deploys_nothing(client, gitops):  # noqa: F811
    _, origin = gitops
    response = client.put(
        "/api/v1/gitops/file",
        json={"path": "README.md", "content": "# homelab\n"},
        headers=OP,
    )
    assert response.status_code == 202, response.text
    action = response.json()
    assert action["target"] == "gitops:file"
    done = wait_for(lambda: action_of(client, action["id"], "succeeded"))
    assert done["result"]["commit"]
    assert _origin_file(origin, "README.md") == "# homelab\n"
    assert "nothing to deploy" in client.get(f"/api/v1/actions/{action['id']}/log").text


def test_edit_refuses_binary_and_escapes(client, gitops):  # noqa: F811
    assert (
        client.put(
            "/api/v1/gitops/file",
            json={"path": "../etc/passwd", "content": "x"},
            headers=OP,
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/v1/gitops/file",
            json={"path": "blob.bin", "content": "a\x00b"},
            headers=OP,
        ).status_code
        == 422
    )
