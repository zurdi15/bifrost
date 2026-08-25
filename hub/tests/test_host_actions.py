"""F14: host reboot/shutdown — the agent answers, or the socket dies first."""

import json

from app.actions import host as host_actions
from tests.conftest import agent_headers, hello_frame
from tests.test_actions import (
    OP,
    action_result,
    action_with_status,
    operator,  # noqa: F401 — fixture
)
from tests.test_containers import wait_for


def host_hello(caps):
    frame = json.loads(hello_frame())
    frame["caps"] = caps
    return json.dumps(frame)


def test_reboot_succeeds_on_the_agent_answer(client, operator):  # noqa: F811
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(host_hello(["system", "host.control"]))
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        response = client.post(
            "/api/v1/actions",
            json={"kind": "host.reboot", "target": f"node:{node_uuid}"},
            headers=OP,
        )
        assert response.status_code == 202, response.text
        assert response.json()["label"] == "reboot testnode"
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "host.reboot"
        ws.send_text(action_result(1, frame["id"], True, {"command": "nsenter …"}))
        done = wait_for(lambda: action_with_status(client, response.json()["id"], "succeeded"))
        assert done["result"]["acknowledged"] is True
        assert done["result"]["command"] == "nsenter …"


def test_shutdown_succeeds_when_the_socket_closes_first(client, operator, monkeypatch):  # noqa: F811
    monkeypatch.setattr(host_actions, "ACK_TIMEOUT_S", 5.0)
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(host_hello(["system", "host.control"]))
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        response = client.post(
            "/api/v1/actions",
            json={"kind": "host.shutdown", "target": f"node:{node_uuid}"},
            headers=OP,
        )
        assert response.status_code == 202, response.text
        assert response.json()["label"] == "shut down testnode"
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "host.shutdown"
        # The host powers off before the agent can answer.
    done = wait_for(lambda: action_with_status(client, response.json()["id"], "succeeded"))
    assert done["result"] == {"acknowledged": False, "socket_closed": True}
    assert "socket closed" in client.get(f"/api/v1/actions/{done['id']}/log").text


def test_host_actions_need_the_capability(client, operator):  # noqa: F811
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(host_hello(["system", "docker", "docker.control"]))
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        response = client.post(
            "/api/v1/actions",
            json={"kind": "host.reboot", "target": f"node:{node_uuid}"},
            headers=OP,
        )
        assert response.status_code == 409
        assert "BIFROST_AGENT_HOST_CONTROL" in response.json()["detail"]
