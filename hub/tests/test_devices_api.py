"""Devices (F19): the app's own endpoints, the operator's list and revoke,
push rules fanning out to phones, and reading that dismisses elsewhere."""

import asyncio
import json
import time

from sqlalchemy import select

from app.alerts.engine import AlertEngine
from app.bus import Event, EventBus
from app.db import session_scope
from app.models import AlertRule, Device, NotificationDelivery
from app.notify.dismiss import dismiss_subscriber
from tests.authutil import CSRF, make_session, make_token, oidc  # noqa: F401

SUB = {"endpoint": "https://push.example/up/abc", "p256dh": "B" * 87, "auth": "a" * 22}


def device(name: str = "Pixel 8") -> tuple[dict, int]:
    token_id, token = make_token("device", name, owner_name="alice", owner_sub="sub-alice")
    return {"Authorization": f"Bearer {token}"}, token_id


def test_push_subscription_lifecycle(client, oidc):  # noqa: F811
    headers, _ = device()
    me = client.get("/api/v1/devices/me", headers=headers).json()
    assert me["name"] == "Pixel 8" and me["owner"] == "alice" and me["push_state"] == "none"
    assert client.put("/api/v1/devices/me/push", json=SUB, headers=headers).status_code == 204
    me = client.get("/api/v1/devices/me", headers=headers).json()
    assert me["push_state"] == "ok" and me["push_host"] == "push.example"
    assert "push_endpoint" not in me  # a capability URL never leaves the hub
    assert client.post("/api/v1/devices/me/test", headers=headers).status_code == 202
    with session_scope() as session:
        [test] = session.scalars(select(NotificationDelivery)).all()
        assert test.kind == "test" and test.target == str(me["id"]) and test.channel == "push"
    assert client.delete("/api/v1/devices/me/push", headers=headers).status_code == 204
    assert client.get("/api/v1/devices/me", headers=headers).json()["push_state"] == "none"
    assert client.post("/api/v1/devices/me/test", headers=headers).status_code == 409


def test_only_https_endpoints(client, oidc):  # noqa: F811
    headers, _ = device()
    bad = {**SUB, "endpoint": "http://push.example/x"}
    assert client.put("/api/v1/devices/me/push", json=bad, headers=headers).status_code == 422
    long = {**SUB, "endpoint": "https://push.example/" + "x" * 2000}
    assert client.put("/api/v1/devices/me/push", json=long, headers=headers).status_code == 422


def test_me_is_for_devices_only(client, oidc):  # noqa: F811
    _, service = make_token("service", "bot")
    as_service = {"Authorization": f"Bearer {service}"}
    assert client.get("/api/v1/devices/me", headers=as_service).status_code == 403
    client.cookies.set("bf_session", make_session())
    assert client.get("/api/v1/devices/me").status_code == 403


def test_operator_lists_and_revokes(client, oidc):  # noqa: F811
    headers, _ = device()
    client.put("/api/v1/devices/me/push", json=SUB, headers=headers)
    client.cookies.set("bf_session", make_session())
    [row] = client.get("/api/v1/devices").json()
    assert row["push_state"] == "ok" and row["revoked_at"] is None
    assert client.delete(f"/api/v1/devices/{row['id']}").status_code == 403  # no CSRF header
    assert client.delete(f"/api/v1/devices/{row['id']}", headers=CSRF).status_code == 204
    [row] = client.get("/api/v1/devices").json()
    assert row["push_state"] == "none" and row["revoked_at"]
    client.cookies.clear()
    assert client.get("/api/v1/devices/me", headers=headers).status_code == 401


def test_app_login_creates_the_device_row(client, oidc):  # noqa: F811
    from app.auth.credentials import mint_code, s256

    verifier = "v" * 43
    with session_scope() as session:
        code = mint_code(
            session,
            "app_login",
            {"challenge": s256(verifier), "sub": "sub-alice", "username": "alice"},
            ttl_s=120,
        )
    body = {
        "code": code,
        "verifier": verifier,
        "name": "Pixel 8",
        "platform": "android",
        "model": "Pixel 8",
        "app_version": "0.1.0",
    }
    answer = client.post("/api/v1/devices/session", json=body).json()
    assert answer["hub"]["vapid_public_key"]
    headers = {"Authorization": f"Bearer {answer['token']}"}
    me = client.get("/api/v1/devices/me", headers=headers).json()
    assert me["id"] == answer["device_id"]
    assert me["model"] == "Pixel 8" and me["app_version"] == "0.1.0"


def _subscribe(client, name: str) -> int:
    headers, _ = device(name)
    client.put("/api/v1/devices/me/push", json=SUB, headers=headers)
    return client.get("/api/v1/devices/me", headers=headers).json()["id"]


def test_push_rule_star_fans_out_to_live_phones(client, oidc):  # noqa: F811
    first = _subscribe(client, "Pixel 8")
    second = _subscribe(client, "Tablet")
    with session_scope() as session:
        session.get(Device, second).push_state = "gone"
        session.add(
            AlertRule(name="phones", kind="node.status", notifier="push", target="*", enabled=True)
        )
    event = Event(
        seq=1,
        ts=int(time.time()),
        topic="node.status",
        data={"uuid": "u", "name": "jotun", "status": "offline"},
    )
    asyncio.run(AlertEngine(EventBus(), lambda: None).handle(event))
    with session_scope() as session:
        rows = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.channel == "push")
        ).all()
        assert [(r.target, r.kind) for r in rows] == [(str(first), "notification")]


def test_push_rule_targets_are_checked(client, oidc):  # noqa: F811
    client.cookies.set("bf_session", make_session())
    for target, code in (("*", 201), ("3", 201), ("pixel", 422), ("", 422)):
        body = {"name": "p", "kind": "node.status", "notifier": "push", "target": target}
        assert client.post("/api/v1/alert-rules", json=body, headers=CSRF).status_code == code


def test_reading_dismisses_on_every_phone(client, oidc):  # noqa: F811
    first = _subscribe(client, "Pixel 8")
    second = _subscribe(client, "Tablet")
    _subscribe(client, "Old")  # revoked below: gets nothing
    client.cookies.set("bf_session", make_session())
    devices = client.get("/api/v1/devices").json()
    old = next(d for d in devices if d["name"] == "Old")["id"]
    client.delete(f"/api/v1/devices/{old}", headers=CSRF)

    async def run() -> None:
        bus = EventBus()
        kicks: list[int] = []
        task = asyncio.create_task(dismiss_subscriber(bus, lambda: kicks.append(1)))
        await asyncio.sleep(0)
        bus.publish("notify.read", {"ids": [4, 5]})
        bus.publish("notify.archived", {"ids": [4]})  # only reads dismiss
        for _ in range(100):
            await asyncio.sleep(0.01)
            if kicks:
                break
        task.cancel()
        assert kicks == [1]

    asyncio.run(run())
    with session_scope() as session:
        rows = session.scalars(select(NotificationDelivery)).all()
        assert sorted(r.target for r in rows) == sorted([str(first), str(second)])
        assert all(r.kind == "dismiss" and r.notification_id is None for r in rows)
        assert {json.dumps(json.loads(r.payload_json)) for r in rows} == {'{"ids": [4, 5]}'}


def test_app_logout_revokes_its_token_and_push(client, oidc):  # noqa: F811
    headers, _ = device()
    client.put("/api/v1/devices/me/push", json=SUB, headers=headers)
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/v1/devices/me", headers=headers).status_code == 401
    with session_scope() as session:
        [row] = session.scalars(select(Device)).all()
        assert row.push_state == "none" and row.push_endpoint is None


def test_live_socket_takes_the_token_as_a_subprotocol(client, oidc):  # noqa: F811
    import pytest
    from starlette.websockets import WebSocketDisconnect

    _, token = make_token("device", "Pixel 8", owner_name="alice", owner_sub="sub-alice")
    with client.websocket_connect("/api/ws/ui", subprotocols=["bifrost.bearer", token]) as ws:
        assert ws.accepted_subprotocol == "bifrost.bearer"
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/api/ws/ui", subprotocols=["bifrost.bearer", "bfd_nope"]) as ws,
    ):
        ws.receive_text()
