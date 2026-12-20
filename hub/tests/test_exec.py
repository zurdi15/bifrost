"""F14: terminals — docker through the agent, k8s through pods/exec."""

import asyncio
import base64
import json
import socket
import threading

import pytest
from websockets.asyncio.server import serve

from tests.authutil import OP, oidc, operator  # noqa: F401 — fixtures
from tests.conftest import agent_headers
from tests.test_actions import action_result, connect_control_agent
from tests.test_containers import wait_for


def _bytes_frame(rpc_id: str, data: bytes) -> str:
    return json.dumps({"t": "action_bytes", "id": rpc_id, "data": base64.b64encode(data).decode()})


def test_docker_terminal_round_trip(client, operator):  # noqa: F811
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as agent:
        node_uuid = connect_control_agent(client, agent)
        target = f"docker:{node_uuid}:romm"
        with client.websocket_connect("/api/ws/exec") as term:
            term.send_text(
                json.dumps(
                    {
                        "token": operator,
                        "target": target,
                        "cmd": ["/bin/bash"],
                        "cols": 100,
                        "rows": 30,
                    }
                )
            )
            frame = json.loads(agent.receive_text())
            assert frame["kind"] == "docker.exec"
            assert frame["params"]["container_id"] == "abc123"
            assert frame["params"]["cmd"] == ["/bin/bash"]
            assert frame["params"]["tty"] is True
            assert frame["params"]["cols"] == 100
            opened = json.loads(term.receive_text())
            assert opened["ok"] is True
            action_id = opened["action"]
            row = client.get(f"/api/v1/actions/{action_id}").json()
            assert row["kind"] == "docker.exec" and row["status"] == "running"
            assert row["label"] == "shell on romm"

            # Prompt from the agent → binary to the browser.
            agent.send_text(_bytes_frame(frame["id"], b"$ "))
            assert term.receive_bytes() == b"$ "
            # Keystrokes from the browser → action_input to the agent.
            term.send_bytes(b"ls\n")
            stdin = json.loads(agent.receive_text())
            assert stdin["t"] == "action_input" and stdin["id"] == frame["id"]
            assert base64.b64decode(stdin["data"]) == b"ls\n"
            term.send_text(json.dumps({"resize": {"cols": 80, "rows": 24}}))
            resize = json.loads(agent.receive_text())
            assert resize["resize"] == {"cols": 80, "rows": 24}
            # The shell ends → the row closes with the exit code.
            agent.send_text(
                action_result(2, frame["id"], True, {"exit_code": 0, "bytes_in": 3, "bytes_out": 2})
            )
            end = json.loads(term.receive_text())
            assert end["end"] is True and end["exit_code"] == 0
        done = wait_for(
            lambda: (lambda a: a if a["status"] == "succeeded" else None)(
                client.get(f"/api/v1/actions/{action_id}").json()
            )
        )
        assert done["result"]["exit_code"] == 0
        assert done["result"]["bytes_in"] == 3
        assert done["result"]["bytes_out"] == 2


def test_docker_terminal_disconnect_cancels_the_action(client, operator):  # noqa: F811
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as agent:
        node_uuid = connect_control_agent(client, agent)
        with client.websocket_connect("/api/ws/exec") as term:
            term.send_text(json.dumps({"token": operator, "target": f"docker:{node_uuid}:romm"}))
            frame = json.loads(agent.receive_text())
            assert frame["params"]["cmd"] == ["/bin/sh"]
            opened = json.loads(term.receive_text())
            action_id = opened["action"]
        # Browser gone → the agent is told to close the shell.
        cancel = json.loads(agent.receive_text())
        assert cancel == {"t": "action_cancel", "id": frame["id"]}
        done = wait_for(
            lambda: (lambda a: a if a["status"] not in ("queued", "running") else None)(
                client.get(f"/api/v1/actions/{action_id}").json()
            )
        )
        assert done["status"] == "cancelled"


def test_terminal_is_operator_gated(client, operator):  # noqa: F811
    with client.websocket_connect("/api/ws/exec") as term:
        term.send_text(json.dumps({"token": "bfs_wrong", "target": "docker:x:y"}))
        assert json.loads(term.receive_text()) == {"error": "forbidden"}


# ── k8s: a fake API server speaking the v4 channel protocol ────────────────


class FakeExecServer:
    """Echoes stdin (channel 0) on stdout (channel 1); "exit" ends the
    session with a Success status on channel 3. Records resizes."""

    def __init__(self) -> None:
        self.port = _free_port()
        self.requests: list[dict] = []
        self.resizes: list[dict] = []
        self.headers: dict = {}
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "FakeExecServer":
        self._thread.start()
        assert self._ready.wait(5)
        return self

    def stop(self) -> None:
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(timeout=5)

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._stop = asyncio.Event()
        self._loop.run_until_complete(self._serve())

    async def _serve(self) -> None:
        async with serve(self._handle, "127.0.0.1", self.port, subprotocols=["v4.channel.k8s.io"]):
            self._ready.set()
            await self._stop.wait()

    async def _handle(self, ws) -> None:  # noqa: ANN001
        self.requests.append({"path": ws.request.path, "subprotocol": ws.subprotocol})
        self.headers = dict(ws.request.headers)
        async for message in ws:
            channel, payload = message[0], message[1:]
            if channel == 4:
                self.resizes.append(json.loads(payload))
            elif channel == 0:
                if payload.strip() == b"exit":
                    await ws.send(b"\x03" + json.dumps({"status": "Success"}).encode())
                    await ws.close()
                    return
                await ws.send(b"\x01" + b"echo: " + payload)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def exec_server():
    server = FakeExecServer().start()
    yield server
    server.stop()


def test_k8s_terminal_through_pods_exec(client, operator, exec_server):  # noqa: F811
    cluster = client.post(
        "/api/v1/k8s/clusters",
        json={
            "name": "fake",
            "api_url": f"http://127.0.0.1:{exec_server.port}",
            "token": "tok-123",
        },
        headers=OP,
    ).json()
    target = f"k8s:{cluster['id']}:deployment:apps:romm"
    with client.websocket_connect("/api/ws/exec") as term:
        term.send_text(
            json.dumps(
                {
                    "token": operator,
                    "target": target,
                    "pod": "romm-7d9f",
                    "container": "romm",
                    "cmd": ["/bin/sh"],
                    "cols": 120,
                    "rows": 40,
                }
            )
        )
        opened = json.loads(term.receive_text())
        assert opened["ok"] is True, opened
        action_id = opened["action"]
        term.send_bytes(b"ls\n")
        assert term.receive_bytes() == b"echo: ls\n"
        term.send_text(json.dumps({"resize": {"cols": 80, "rows": 24}}))
        term.send_bytes(b"exit\n")
        end = json.loads(term.receive_text())
        assert end["end"] is True and end["exit_code"] == 0

    request = exec_server.requests[0]
    assert request["subprotocol"] == "v4.channel.k8s.io"
    assert request["path"].startswith("/api/v1/namespaces/apps/pods/romm-7d9f/exec?")
    assert "command=%2Fbin%2Fsh" in request["path"]
    assert "container=romm" in request["path"]
    assert "tty=true" in request["path"] and "stdin=true" in request["path"]
    assert exec_server.headers.get("authorization") == "Bearer tok-123"
    assert exec_server.resizes[0] == {"Width": 120, "Height": 40}
    assert {"Width": 80, "Height": 24} in exec_server.resizes
    done = wait_for(
        lambda: (lambda a: a if a["status"] == "succeeded" else None)(
            client.get(f"/api/v1/actions/{action_id}").json()
        )
    )
    assert done["kind"] == "k8s.exec"
    assert done["result"] == {"exit_code": 0, "bytes_in": 8, "bytes_out": 9}
