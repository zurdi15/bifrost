"""F17: the OIDC login — browser and app flows, break-glass."""

import re
import time

import pytest

from app.api.auth import safe_next
from app.auth.credentials import s256, sha256
from app.config import settings
from app.db import session_scope
from app.models import OneTimeCode
from tests.authutil import CSRF, PUBLIC, callback, fake_provider, oidc  # noqa: F401

ALICE = {"sub": "u-1", "preferred_username": "alice", "name": "Alice", "groups": ["admins"]}
VERIFIER = "v" * 43


def test_login_is_404_without_oidc(client):
    assert client.get("/api/v1/auth/oidc/login", follow_redirects=False).status_code == 404
    assert client.get("/api/v1/auth/me").json()["mode"] == "off"


def test_login_redirects_with_the_public_callback(client, oidc, monkeypatch):  # noqa: F811
    seen = fake_provider(monkeypatch, ALICE)
    resp = client.get("/api/v1/auth/oidc/login?next=/nodes", follow_redirects=False)
    assert resp.status_code == 307
    assert seen["redirect_uri"] == f"{PUBLIC}/api/v1/auth/oidc/callback"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/nodes?x=1", "/nodes?x=1"),
        ("//evil.example", "/"),
        ("/\\evil.example", "/"),
        ("https://evil.example/", "/"),
        (None, "/"),
    ],
)
def test_next_must_be_a_local_path(value, expected):
    assert safe_next(value) == expected


def test_callback_opens_a_session_and_returns_to_next(client, oidc, monkeypatch):  # noqa: F811
    fake_provider(monkeypatch, ALICE)
    client.get("/api/v1/auth/oidc/login?next=/updates", follow_redirects=False)
    resp = callback(client)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/updates"
    cookie = resp.headers["set-cookie"]
    assert "bf_session=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    me = client.get("/api/v1/auth/me").json()
    assert me == {
        "kind": "user",
        "name": "alice",
        "owner": None,
        "can_operate": True,
        "mode": "oidc",
        "login_url": "/api/v1/auth/oidc/login",
    }
    # A cookie write needs the SPA's header; with it, it operates.
    assert client.post("/api/v1/control/verify").status_code == 403
    assert client.post("/api/v1/control/verify", headers=CSRF).status_code == 204


def test_operator_groups_gate_the_login(client, oidc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "oidc_operator_groups", "admins, ops")
    fake_provider(monkeypatch, {**ALICE, "groups": ["family"]})
    assert callback(client).headers["location"] == "/?login_error=forbidden"
    assert client.get("/api/v1/auth/me").json()["kind"] == "none"
    fake_provider(monkeypatch, {**ALICE, "groups": ["ops"]})
    assert callback(client).headers["location"] == "/"


def test_provider_errors_come_back_as_failed(client, oidc, monkeypatch):  # noqa: F811
    fake_provider(monkeypatch, error="access_denied")
    assert callback(client).headers["location"] == "/?login_error=failed"


def test_logout_revokes_the_session(client, oidc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "oidc_logout_url", "https://sso.example.com/logout")
    fake_provider(monkeypatch, ALICE)
    callback(client)
    value = client.cookies.get("bf_session")
    assert client.post("/api/v1/auth/logout", headers=CSRF).json() == {
        "logout_url": "https://sso.example.com/logout"
    }
    assert client.get("/api/v1/auth/me").json()["kind"] == "none"
    # The old cookie value is dead on the hub, not only in this browser.
    client.cookies.set("bf_session", value)
    assert client.get("/api/v1/auth/me").json()["kind"] == "none"


def test_sessions_list_and_revoke_others(client, oidc, monkeypatch):  # noqa: F811
    fake_provider(monkeypatch, ALICE)
    callback(client)
    first = client.cookies.get("bf_session")
    client.cookies.clear()
    callback(client)
    rows = client.get("/api/v1/auth/sessions").json()
    assert len(rows) == 2 and sum(r["current"] for r in rows) == 1
    other = next(r for r in rows if not r["current"])
    assert client.delete(f"/api/v1/auth/sessions/{other['id']}").status_code == 403  # no header
    assert client.delete(f"/api/v1/auth/sessions/{other['id']}", headers=CSRF).status_code == 204
    assert len(client.get("/api/v1/auth/sessions").json()) == 1
    client.cookies.set("bf_session", first)
    assert client.get("/api/v1/auth/me").json()["kind"] == "none"


# ── the app flow ────────────────────────────────────────────────────────────


def _app_code(client, monkeypatch, claims=ALICE) -> str:
    fake_provider(monkeypatch, claims)
    resp = client.get(
        f"/api/v1/auth/oidc/login?app_challenge={s256(VERIFIER)}", follow_redirects=False
    )
    assert resp.status_code == 307
    page = callback(client)
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    match = re.search(r"dev\.zurdi\.bifrost://auth\?code=([A-Za-z0-9_-]+)", page.text)
    assert match, page.text
    return match.group(1)


def _exchange(client, code: str, verifier: str = VERIFIER):
    return client.post(
        "/api/v1/devices/session",
        json={"code": code, "verifier": verifier, "name": "Pixel 8", "platform": "android"},
    )


def test_app_login_trades_a_code_for_a_device_token(client, oidc, monkeypatch):  # noqa: F811
    code = _app_code(client, monkeypatch)
    # The browser that did the dance got no session: the app gets a token.
    assert client.cookies.get("bf_session") is None
    body = _exchange(client, code).json()
    assert body["token"].startswith("bfd_")
    assert body["owner"] == {"sub": "u-1", "username": "alice"}
    assert body["scopes"] == ["operate"]
    assert set(body["hub"]) == {"version", "api", "vapid_public_key"}
    client.cookies.clear()
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['token']}"}).json()
    assert (me["kind"], me["name"], me["owner"], me["can_operate"]) == (
        "device",
        "Pixel 8",
        "alice",
        True,
    )
    # Codes are single use.
    assert _exchange(client, code).status_code == 401


def test_a_wrong_verifier_burns_the_code(client, oidc, monkeypatch):  # noqa: F811
    code = _app_code(client, monkeypatch)
    assert _exchange(client, code, verifier="w" * 43).status_code == 401
    assert _exchange(client, code).status_code == 401


def test_app_codes_expire(client, oidc, monkeypatch):  # noqa: F811
    code = _app_code(client, monkeypatch)
    with session_scope() as session:
        session.get(OneTimeCode, sha256(code)).expires_at = int(time.time()) - 1
    assert _exchange(client, code).status_code == 401


def test_app_login_refused_by_groups_goes_back_to_the_app(client, oidc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "oidc_operator_groups", "admins")
    fake_provider(monkeypatch, {**ALICE, "groups": []})
    client.get(f"/api/v1/auth/oidc/login?app_challenge={s256(VERIFIER)}", follow_redirects=False)
    page = callback(client)
    assert "dev.zurdi.bifrost://auth?error=forbidden" in page.text


def test_a_malformed_challenge_is_refused(client, oidc):  # noqa: F811
    resp = client.get("/api/v1/auth/oidc/login?app_challenge=short", follow_redirects=False)
    assert resp.status_code == 422


# ── break-glass ─────────────────────────────────────────────────────────────


def test_break_glass_link_logs_in_once(client, oidc, monkeypatch, capsys):  # noqa: F811
    from app.cli import main

    monkeypatch.setattr(settings, "oidc_operator_groups", "admins")
    assert main(["login-link", "--minutes", "5"]) == 0
    link = capsys.readouterr().out.strip()
    assert link.startswith(f"{PUBLIC}/api/v1/auth/break-glass?code=")
    path = link.removeprefix(PUBLIC)
    resp = client.get(path, follow_redirects=False)
    assert resp.headers["location"] == "/"
    me = client.get("/api/v1/auth/me").json()
    # Not in any operator group, and still allowed: that is the point.
    assert (me["kind"], me["name"], me["can_operate"]) == ("user", "break-glass", True)
    client.cookies.clear()
    assert client.get(path, follow_redirects=False).headers["location"] == "/?login_error=expired"
