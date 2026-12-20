"""With OIDC the whole hub is behind the login, like any other service."""

import pytest
from starlette.websockets import WebSocketDisconnect

from app.config import settings
from tests.authutil import CSRF, PUBLIC, bearer, make_session, make_token, oidc  # noqa: F401

READS = [
    "/api/v1/nodes",
    "/api/v1/containers",
    "/api/v1/bookmarks",
    "/api/v1/notifications",
    "/api/v1/events",
    "/api/v1/alert-rules",
    "/api/v1/gateway/routes",
    "/api/v1/k8s/clusters",
]
OPEN = ["/api/v1/health", "/api/v1/control", "/api/v1/auth/me"]


def test_without_oidc_nothing_changes(client):
    for path in READS:
        assert client.get(path).status_code == 200, path
    assert (
        client.post("/api/v1/bookmarks", json={"name": "x", "url": "https://x"}).status_code == 201
    )


def test_reading_needs_a_login(client, oidc):  # noqa: F811
    assert client.get("/api/v1/control").json()["read_open"] is False
    for path in READS:
        assert client.get(path).status_code == 401, path
    for path in OPEN:
        assert client.get(path).status_code == 200, path
    client.cookies.set("bf_session", make_session())
    for path in READS:
        assert client.get(path).status_code == 200, path


def test_machine_tokens_read_but_producers_do_not(client, oidc):  # noqa: F811
    _, service = make_token("service", name="caddy-sync")
    _, producer = make_token("producer", name="ci")
    assert client.get("/api/v1/gateway/routes", headers=bearer(service)).status_code == 200
    assert client.get("/api/v1/nodes", headers=bearer(producer)).status_code == 403


def test_every_write_needs_a_login_and_the_csrf_header(client, oidc):  # noqa: F811
    body = {"name": "x", "url": "https://x"}
    assert client.post("/api/v1/bookmarks", json=body).status_code == 401
    client.cookies.set("bf_session", make_session())
    assert client.post("/api/v1/bookmarks", json=body).status_code == 403
    assert client.post("/api/v1/bookmarks", json=body, headers=CSRF).status_code == 201
    assert client.post(
        "/api/v1/notifications/read", json={"ids": []}, headers=CSRF
    ).status_code in (
        200,
        204,
    )


def test_public_read_keeps_the_dashboard_open(client, oidc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "public_read", True)
    assert client.get("/api/v1/control").json()["read_open"] is True
    assert client.get("/api/v1/nodes").status_code == 200
    assert (
        client.post("/api/v1/bookmarks", json={"name": "x", "url": "https://x"}).status_code == 401
    )


def test_the_live_socket_is_gated(client, oidc):  # noqa: F811
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/ws/ui") as ws:
        ws.receive_text()
    client.cookies.set("bf_session", make_session())
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/api/ws/ui", headers={"origin": "https://evil.example"}) as ws,
    ):
        ws.receive_text()
    with client.websocket_connect("/api/ws/ui", headers={"origin": PUBLIC}) as ws:
        ws.send_text('{"ping": true}')
        assert "pong" in ws.receive_text()
    client.cookies.clear()
    _, token = make_token("device", owner_name="alice")
    with client.websocket_connect("/api/ws/ui", headers=bearer(token)) as ws:
        ws.send_text('{"ping": true}')
        assert "pong" in ws.receive_text()


def test_action_logs_are_gated(client, oidc):  # noqa: F811
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/ws/actions/1") as ws:
        ws.receive_text()
