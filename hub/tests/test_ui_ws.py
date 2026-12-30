import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect

from app.bus import EventBus
from app.ws import ui_ws
from tests.conftest import agent_headers, hello_frame


def test_snapshot_and_status_broadcast(client):
    snapshot = client.get("/api/v1/snapshot").json()
    assert snapshot["nodes"] == []
    base_seq = snapshot["seq"]

    with client.websocket_connect("/api/ws/ui") as ui:
        with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as agent:
            agent.send_text(hello_frame(hostname="freyja"))
            agent.receive_text()

            event = json.loads(ui.receive_text())
            assert event["topic"] == "node.status"
            assert event["data"]["status"] == "online"
            assert event["seq"] > base_seq

        # Agent socket closed → offline broadcast reaches the UI.
        event = json.loads(ui.receive_text())
        assert event["topic"] == "node.status"
        assert event["data"]["status"] == "offline"


def test_ui_ping_returns_current_seq(client):
    with client.websocket_connect("/api/ws/ui") as ui:
        ui.send_text(json.dumps({"ping": True}))
        pong = json.loads(ui.receive_text())
        assert pong["pong"] is True
        assert "seq" in pong


def test_ui_subscription_filter(client):
    with client.websocket_connect("/api/ws/ui") as ui:
        ui.send_text(json.dumps({"sub": ["events"], "ping": True}))
        json.loads(ui.receive_text())  # pong confirms the sub was applied

        with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as agent:
            agent.send_text(hello_frame())
            agent.receive_text()

        # node.status is category 'nodes' — filtered out. Only the pong arrives.
        ui.send_text(json.dumps({"ping": True}))
        msg = json.loads(ui.receive_text())
        assert msg.get("pong") is True


@pytest.mark.parametrize("notices_first", ["sender", "receiver"])
def test_a_dropped_client_leaves_no_queue_behind(monkeypatch, caplog, notices_first):
    """Either side may find out that the client is gone: an event that cannot
    be sent, or the disconnect itself. Nothing is raised and the bus forgets it."""
    bus = EventBus()

    async def allowed(_ws) -> bool:
        return True

    monkeypatch.setattr(ui_ws, "socket_allowed", allowed)
    monkeypatch.setattr(ui_ws, "ws_subprotocol", lambda _ws: None)

    class DroppedSocket:
        app = SimpleNamespace(state=SimpleNamespace(bus=bus))

        async def accept(self, **_kw) -> None:
            self.sent = asyncio.Event()

        async def send_text(self, _text: str) -> None:
            self.sent.set()
            raise WebSocketDisconnect(1006)

        async def receive_text(self) -> str:
            await self.sent.wait()
            if notices_first == "sender":
                await asyncio.sleep(3600)  # a silent drop: no disconnect ever comes
            raise WebSocketDisconnect(1006)

        async def close(self) -> None:
            raise RuntimeError("already closed")

    async def run() -> None:
        connection = asyncio.create_task(ui_ws.ui_ws(DroppedSocket()))
        await asyncio.sleep(0.01)  # both sides are now waiting
        assert len(bus._subscribers) == 1
        bus.publish("node.status", {"uuid": "x"})
        await asyncio.wait_for(connection, timeout=5)

    asyncio.run(run())
    assert not bus._subscribers
    assert not caplog.records
