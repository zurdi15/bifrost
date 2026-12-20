from app.config import settings
from tests.conftest import agent_headers, hello_frame

OP = {"X-Bifrost-Operator": "s3cret"}


def test_control_off_hides_the_control_plane(client, monkeypatch):
    monkeypatch.setattr(settings, "operator_key", "")
    monkeypatch.setattr(settings, "control", "")
    assert client.get("/api/v1/control").json() == {
        "mode": "off",
        "login_url": None,
        "read_open": True,
    }
    assert client.post("/api/v1/control/verify", headers=OP).status_code == 404
    assert client.post("/api/v1/actions", json={"kind": "x", "target": "y"}).status_code == 404
    # Reading history stays open even when there is nothing to write.
    assert client.get("/api/v1/actions").status_code == 200


def test_operator_key_gates_writes(client, monkeypatch):
    monkeypatch.setattr(settings, "operator_key", "s3cret")
    assert client.get("/api/v1/control").json() == {
        "mode": "key",
        "login_url": None,
        "read_open": True,
    }
    assert client.post("/api/v1/control/verify").status_code == 401
    assert (
        client.post("/api/v1/control/verify", headers={"X-Bifrost-Operator": "wrong"}).status_code
        == 401
    )
    assert client.post("/api/v1/control/verify", headers=OP).status_code == 204


def test_control_open_needs_no_key(client, monkeypatch):
    monkeypatch.setattr(settings, "operator_key", "")
    monkeypatch.setattr(settings, "control", "open")
    assert client.get("/api/v1/control").json() == {
        "mode": "open",
        "login_url": None,
        "read_open": True,
    }
    assert client.post("/api/v1/control/verify").status_code == 204


def test_node_exposes_agent_caps(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        ws.receive_text()
        node = client.get("/api/v1/nodes").json()[0]
        assert node["caps"] == ["system"]
    assert client.get("/api/v1/nodes").json()[0]["caps"] == []
