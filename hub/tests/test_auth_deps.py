"""F17: who may write — credential kinds, modes, CSRF, requested_by."""

import time

import pytest

from app.auth.credentials import sha256
from app.auth.deps import Actor, stamp
from app.config import settings
from app.db import session_scope
from app.models import AuthSession, MachineToken
from tests.authutil import CSRF, bearer, make_session, make_token, oidc  # noqa: F401

VERIFY = "/api/v1/control/verify"


def _verify(client, headers=None):
    return client.post(VERIFY, headers=headers or {}).status_code


# ── modes ───────────────────────────────────────────────────────────────────


def test_mode_matrix(client, monkeypatch):
    for key, control, issuer, mode in [
        ("", "", "", "off"),
        ("", "open", "", "open"),
        ("k", "", "", "key"),
        ("k", "open", "https://sso.example.com", "oidc"),
    ]:
        monkeypatch.setattr(settings, "operator_key", key)
        monkeypatch.setattr(settings, "control", control)
        monkeypatch.setattr(settings, "oidc_issuer", issuer)
        assert client.get("/api/v1/control").json()["mode"] == mode
    monkeypatch.setattr(settings, "oidc_issuer", "")
    monkeypatch.setattr(settings, "operator_key", "")
    monkeypatch.setattr(settings, "control", "")
    assert _verify(client) == 404
    monkeypatch.setattr(settings, "control", "open")
    assert _verify(client) == 204


def test_key_mode_also_takes_service_tokens(client, monkeypatch):
    monkeypatch.setattr(settings, "operator_key", "s3cret")
    _, token = make_token("service")
    assert _verify(client) == 401
    assert _verify(client, bearer(token)) == 204
    assert _verify(client, {"X-Bifrost-Operator": "s3cret"}) == 204


def test_the_key_still_works_beside_oidc(client, oidc, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(settings, "operator_key", "s3cret")
    monkeypatch.setattr("app.auth.deps._key_warned", False)
    assert _verify(client, {"X-Bifrost-Operator": "s3cret"}) == 204
    assert "deprecated" in caplog.text
    monkeypatch.setattr(settings, "operator_key", "")
    assert _verify(client, {"X-Bifrost-Operator": "s3cret"}) == 401


# ── credential kinds ────────────────────────────────────────────────────────


def test_session_cookie_needs_the_csrf_header(client, oidc):  # noqa: F811
    client.cookies.set("bf_session", make_session())
    assert _verify(client) == 403
    assert _verify(client, CSRF) == 204
    # Reads behind the gate need no header: a cross-site GET can't read the answer.
    assert client.get("/api/v1/tokens").status_code == 200


def test_bearer_tokens_need_no_csrf_header(client, oidc):  # noqa: F811
    _, token = make_token("service")
    assert _verify(client, bearer(token)) == 204


def test_a_producer_token_cannot_operate(client, oidc):  # noqa: F811
    _, token = make_token("producer")
    assert _verify(client, bearer(token)) == 403


def test_a_bad_bearer_is_not_rescued_by_a_cookie(client, oidc):  # noqa: F811
    client.cookies.set("bf_session", make_session())
    assert _verify(client, {**CSRF, **bearer("bfs_nope")}) == 401


@pytest.mark.parametrize("change", ["revoked", "expired"])
def test_dead_tokens(client, oidc, change):  # noqa: F811
    token_id, token = make_token("service")
    with session_scope() as session:
        row = session.get(MachineToken, token_id)
        if change == "revoked":
            row.revoked_at = int(time.time())
        else:
            row.expires_at = int(time.time()) - 1
    assert _verify(client, bearer(token)) == 401


def test_an_idle_device_stops_working(client, oidc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "device_idle_d", 90)
    token_id, token = make_token("device", owner_name="alice")
    assert _verify(client, bearer(token)) == 204
    with session_scope() as session:
        session.get(MachineToken, token_id).last_used_at = int(time.time()) - 91 * 86_400
    assert _verify(client, bearer(token)) == 401


def test_token_use_is_recorded_at_most_once_a_minute(client, oidc):  # noqa: F811
    token_id, token = make_token("service")
    _verify(client, bearer(token))
    with session_scope() as session:
        first = session.get(MachineToken, token_id).last_used_at
        assert first is not None
        session.get(MachineToken, token_id).last_used_at = first - 30
    _verify(client, bearer(token))
    with session_scope() as session:
        assert session.get(MachineToken, token_id).last_used_at == first - 30


@pytest.mark.parametrize("change", ["revoked", "expired"])
def test_dead_sessions(client, oidc, change):  # noqa: F811
    value = make_session(revoked=change == "revoked", expires_in=-1 if change == "expired" else 60)
    client.cookies.set("bf_session", value)
    assert _verify(client, CSRF) == 401


def test_sessions_roll_their_expiry(client, oidc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "session_ttl_d", 30)
    value = make_session(expires_in=3600)
    with session_scope() as session:
        session.get(AuthSession, sha256(value)).last_seen_at -= 120
    client.cookies.set("bf_session", value)
    assert client.get("/api/v1/auth/me").json()["kind"] == "user"
    with session_scope() as session:
        row = session.get(AuthSession, sha256(value))
        assert row.expires_at > time.time() + 29 * 86_400


def test_groups_are_checked_on_every_request(client, oidc, monkeypatch):  # noqa: F811
    client.cookies.set("bf_session", make_session(groups=["admins"]))
    monkeypatch.setattr(settings, "oidc_operator_groups", "admins")
    assert _verify(client, CSRF) == 204
    monkeypatch.setattr(settings, "oidc_operator_groups", "ops")
    assert _verify(client, CSRF) == 403
    assert client.get("/api/v1/auth/me").json()["can_operate"] is False


# ── alert rules (N12) ───────────────────────────────────────────────────────


RULE = {"name": "r", "kind": "*", "notifier": "inbox"}


def test_alert_rules_are_open_without_logins(client, monkeypatch):
    monkeypatch.setattr(settings, "operator_key", "s3cret")
    assert client.post("/api/v1/alert-rules", json=RULE).status_code == 201


def test_alert_rules_need_operate_with_oidc(client, oidc):  # noqa: F811
    assert client.post("/api/v1/alert-rules", json=RULE).status_code == 401
    # Reading them stays open.
    assert client.get("/api/v1/alert-rules").status_code == 200
    client.cookies.set("bf_session", make_session())
    assert client.post("/api/v1/alert-rules", json=RULE, headers=CSRF).status_code == 201


# ── requested_by ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("actor", "claimed", "expected"),
    [
        (Actor(kind="user", name="alice"), "telegram:mallory", "user:alice"),
        (Actor(kind="device", name="Pixel 8", owner="alice"), None, "user:alice (Pixel 8)"),
        (Actor(kind="service", name="bot"), "telegram:alice", "service:bot · telegram:alice"),
        (Actor(kind="service", name="bot"), None, "service:bot"),
        (Actor(kind="operator-key", name="operator-key"), "telegram:alice", "telegram:alice"),
        (Actor(kind="operator-key", name="operator-key"), None, "operator-key"),
        (Actor(kind="open", name="open"), "telegram:alice", "telegram:alice"),
        (Actor(kind="open", name="open"), None, None),
    ],
)
def test_requested_by_comes_from_the_actor(actor, claimed, expected):
    params = {"x": 1, **({"requested_by": claimed} if claimed else {})}
    out = stamp(params, actor)
    assert out.get("requested_by") == expected
    assert out["x"] == 1


def test_actions_are_stamped_server_side(client, oidc):  # noqa: F811
    from tests.conftest import agent_headers
    from tests.test_actions import connect_control_agent

    _, token = make_token("service", name="telegram-bot")
    client.cookies.set("bf_session", make_session("alice"))
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        target = f"docker:{connect_control_agent(client, ws)}:romm"
        body = {"kind": "docker.restart", "target": target, "params": {"requested_by": "eve"}}
        as_user = client.post("/api/v1/actions", json=body, headers=CSRF)
        assert as_user.status_code == 202, as_user.text
        assert as_user.json()["requested_by"] == "user:alice"
        client.cookies.clear()
        as_bot = client.post("/api/v1/actions", json=body, headers=bearer(token))
        assert as_bot.json()["requested_by"] == "service:telegram-bot · eve"
