import json
import time

import pytest

from app.config import settings
from tests.conftest import agent_headers, hello_frame
from tests.test_containers import ROMM, containers_full_frame, wait_for

OP = {"X-Bifrost-Operator": "s3cret"}


def control_hello(caps: list[str]) -> str:
    frame = json.loads(hello_frame())
    frame["caps"] = caps
    return json.dumps(frame)


def action_log(rpc_id: str, chunk: str) -> str:
    return json.dumps({"t": "action_log", "id": rpc_id, "ts": int(time.time()), "chunk": chunk})


def action_result(seq: int, rpc_id: str, ok: bool, result: dict | None = None, error="") -> str:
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


@pytest.fixture
def operator(monkeypatch):
    monkeypatch.setattr(settings, "operator_key", "s3cret")


def action_with_status(client, action_id: int, status: str) -> dict | None:
    data = client.get(f"/api/v1/actions/{action_id}").json()
    return data if data["status"] == status else None


def connect_control_agent(client, ws):
    ws.send_text(control_hello(["system", "docker", "docker.control"]))
    node_uuid = json.loads(ws.receive_text())["node_uuid"]
    ws.send_text(containers_full_frame(1, [ROMM]))
    wait_for(lambda: client.get("/api/v1/containers").json() or None)
    return node_uuid


def test_docker_action_round_trip(client, operator):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        node_uuid = connect_control_agent(client, ws)
        target = f"docker:{node_uuid}:romm"

        response = client.post(
            "/api/v1/actions",
            json={"kind": "docker.restart", "target": target},
            headers=OP,
        )
        assert response.status_code == 202, response.text
        action = response.json()
        assert action["status"] == "queued"
        assert action["label"] == "restart romm"

        frame = json.loads(ws.receive_text())
        assert frame["t"] == "action"
        assert frame["kind"] == "docker.restart"
        assert frame["id"] == f"a-{action['id']}"
        assert frame["params"]["container_id"] == "abc123"
        assert frame["params"]["name"] == "romm"

        with client.websocket_connect(f"/api/ws/actions/{action['id']}") as follow:
            ws.send_text(action_log(frame["id"], "restarting…\n"))
            ws.send_text(action_result(2, frame["id"], True, {"exit": 0}))

            frames = []
            while True:
                data = json.loads(follow.receive_text())
                frames.append(data)
                if "status" in data:
                    break
            assert frames[-1] == {"status": "succeeded", "error": None, "result": {"exit": 0}}
            assert "restarting…\n" in "".join(f.get("log", "") for f in frames)

        done = wait_for(lambda: action_with_status(client, action["id"], "succeeded"))
        assert done["result"] == {"exit": 0}
        assert done["finished_at"] >= done["started_at"]
        assert "restarting…" in client.get(f"/api/v1/actions/{action['id']}/log").text

        listed = client.get("/api/v1/actions", params={"target": target}).json()
        assert [a["id"] for a in listed] == [action["id"]]
        events = wait_for(
            lambda: client.get("/api/v1/events", params={"kind": "action.finished"}).json() or None
        )
        assert events[0]["payload"]["label"] == "restart romm"
        assert events[0]["payload"]["node_uuid"] == node_uuid


def test_failed_result_marks_action_failed(client, operator):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        node_uuid = connect_control_agent(client, ws)
        action = client.post(
            "/api/v1/actions",
            json={
                "kind": "docker.stop",
                "target": f"docker:{node_uuid}:romm",
                "params": {"timeout": 5},
            },
            headers=OP,
        ).json()
        frame = json.loads(ws.receive_text())
        assert frame["params"]["timeout"] == 5
        ws.send_text(action_result(2, frame["id"], False, None, "no such container"))

        failed = wait_for(lambda: action_with_status(client, action["id"], "failed"))
        assert failed["error"] == "no such container"
        events = wait_for(
            lambda: client.get("/api/v1/events", params={"kind": "action.failed"}).json() or None
        )
        assert events[0]["severity"] == "warning"


def test_submission_is_validated(client, operator):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        node_uuid = connect_control_agent(client, ws)
        base = {"target": f"docker:{node_uuid}:romm"}
        assert (
            client.post(
                "/api/v1/actions", json={"kind": "docker.fly", **base}, headers=OP
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/actions", json={"kind": "docker.restart", "target": "nope"}, headers=OP
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/actions",
                json={"kind": "docker.restart", "target": f"docker:{node_uuid}:ghost"},
                headers=OP,
            ).status_code
            == 404
        )
        assert (
            client.post("/api/v1/actions", json={"kind": "docker.restart", **base}).status_code
            == 403
        )

    # Agent gone → offline node → 409.
    assert (
        client.post(
            "/api/v1/actions", json={"kind": "docker.restart", **base}, headers=OP
        ).status_code
        == 409
    )


def test_agent_without_control_cap_is_refused(client, operator):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello(["system", "docker"]))
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_full_frame(1, [ROMM]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)
        response = client.post(
            "/api/v1/actions",
            json={"kind": "docker.restart", "target": f"docker:{node_uuid}:romm"},
            headers=OP,
        )
        assert response.status_code == 409
        assert "BIFROST_AGENT_CONTROL" in response.json()["detail"]


def test_orphan_result_closes_the_row(client, operator):
    """The hub restarted while the agent worked: a result for an action nobody
    awaits must still close its row and publish the outcome."""
    from app.db import session_scope
    from app.models import Action

    with session_scope() as session:
        session.add(
            Action(kind="docker.pull", target="docker:x:y", label="pull y", status="running")
        )
        session.flush()
        action_id = session.query(Action).one().id  # noqa: F841

    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(control_hello(["system", "docker", "docker.control"]))
        ws.receive_text()
        ws.send_text(action_result(1, f"a-{action_id}", True, {"pulled": True}))
        done = wait_for(lambda: action_with_status(client, action_id, "succeeded"))
        assert done["result"] == {"pulled": True}


def test_logs_stream_through_the_agent(client, operator):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        node_uuid = connect_control_agent(client, ws)
        with client.websocket_connect("/api/ws/logs") as logs:
            logs.send_text(
                json.dumps({"operator": "s3cret", "target": f"docker:{node_uuid}:romm", "tail": 50})
            )
            assert json.loads(logs.receive_text()) == {"ok": True}
            frame = json.loads(ws.receive_text())
            assert frame["kind"] == "docker.logs"
            assert frame["id"].startswith("s-")
            assert frame["params"] == {"container_id": "abc123", "name": "romm", "tail": 50}
            ws.send_text(action_log(frame["id"], "line one\n"))
            assert json.loads(logs.receive_text()) == {"log": "line one\n"}
        # Viewer left → the agent is told to stop streaming.
        cancel = json.loads(ws.receive_text())
        assert cancel == {"t": "action_cancel", "id": frame["id"]}


def test_logs_stream_requires_operator(client, operator):
    with client.websocket_connect("/api/ws/logs") as logs:
        logs.send_text(json.dumps({"operator": "wrong", "target": "docker:x:y"}))
        assert json.loads(logs.receive_text()) == {"error": "forbidden"}


def test_inspect_masks_secrets(client, operator):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        node_uuid = connect_control_agent(client, ws)
        # The endpoint awaits the agent, so drive the reply from the socket
        # while the request is in flight: TestClient runs the app in a portal
        # thread, so a background thread can issue the HTTP call.
        import threading

        holder: dict = {}

        def call() -> None:
            holder["response"] = client.get(
                "/api/v1/inspect", params={"target": f"docker:{node_uuid}:romm"}, headers=OP
            )

        thread = threading.Thread(target=call)
        thread.start()
        frame = json.loads(ws.receive_text())
        assert frame["kind"] == "docker.inspect"
        ws.send_text(
            action_result(
                2,
                frame["id"],
                True,
                {"image": "romm:4.6", "env": ["DB_PASSWD=hunter2", "TZ=Europe/Madrid"]},
            )
        )
        thread.join(timeout=5)
        body = holder["response"].json()
        assert body["source"] == "docker"
        assert body["env"] == [
            {"name": "DB_PASSWD", "value": "•••", "masked": True},
            {"name": "TZ", "value": "Europe/Madrid", "masked": False},
        ]
