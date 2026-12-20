"""F17: the logs/exec WebSockets — token frame, cookie only from our own
Origin, the legacy operator frame."""

import json

from app.config import settings
from tests.authutil import PUBLIC, make_session, make_token, oidc  # noqa: F401

# Past the gate, a bogus target answers with its own error: anything but
# "forbidden" proves the identity was accepted.
BOGUS = "nope"


def _first_answer(client, frame: dict, headers: dict | None = None) -> dict:
    with client.websocket_connect("/api/ws/logs", headers=headers or {}) as ws:
        ws.send_text(json.dumps({"target": BOGUS, **frame}))
        return json.loads(ws.receive_text())


def test_token_frame(client, oidc):  # noqa: F811
    _, token = make_token("service")
    assert _first_answer(client, {"token": token}) != {"error": "forbidden"}
    _, producer = make_token("producer", name="p")
    assert _first_answer(client, {"token": producer}) == {"error": "forbidden"}
    assert _first_answer(client, {"token": "bfs_wrong"}) == {"error": "forbidden"}


def test_cookie_only_from_the_hubs_own_origin(client, oidc):  # noqa: F811
    client.cookies.set("bf_session", make_session())
    assert _first_answer(client, {}, {"origin": PUBLIC}) != {"error": "forbidden"}
    assert _first_answer(client, {}, {"origin": "https://evil.example"}) == {"error": "forbidden"}
    assert _first_answer(client, {}) == {"error": "forbidden"}


def test_legacy_operator_frame(client, oidc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "operator_key", "s3cret")
    assert _first_answer(client, {"operator": "s3cret"}) != {"error": "forbidden"}
    assert _first_answer(client, {"operator": "wrong"}) == {"error": "forbidden"}


def test_exec_is_gated_the_same_way(client, oidc):  # noqa: F811
    with client.websocket_connect("/api/ws/exec") as ws:
        ws.send_text(json.dumps({"target": "docker:x:y"}))
        assert json.loads(ws.receive_text()) == {"error": "forbidden"}
