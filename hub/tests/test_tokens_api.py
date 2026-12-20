"""F17: machine tokens over the API and the CLI."""

from app.auth.deps import actor_from_token
from tests.authutil import CSRF, bearer, make_session, make_token, oidc  # noqa: F401


def _signed_in(client):
    client.cookies.set("bf_session", make_session("alice"))


def test_create_shows_the_token_once(client, oidc):  # noqa: F811
    _signed_in(client)
    created = client.post(
        "/api/v1/tokens", json={"kind": "service", "name": "bot"}, headers=CSRF
    ).json()
    token = created["token"]
    assert token.startswith("bfs_")
    assert created["prefix"] == token[:12]
    assert created["scopes"] == ["operate"]
    assert created["created_by"] == "user:alice"
    listed = client.get("/api/v1/tokens").json()
    assert len(listed) == 1 and "token" not in listed[0]
    assert all(token not in str(v) for v in listed[0].values())


def test_producer_tokens_default_to_notify(client, oidc):  # noqa: F811
    _signed_in(client)
    body = client.post(
        "/api/v1/tokens", json={"kind": "producer", "name": "backups"}, headers=CSRF
    ).json()
    assert body["token"].startswith("bfp_") and body["scopes"] == ["notify"]
    both = client.post(
        "/api/v1/tokens",
        json={"kind": "service", "name": "x", "scopes": ["operate", "notify"]},
        headers=CSRF,
    ).json()
    assert both["scopes"] == ["operate", "notify"]


def test_validation(client, oidc):  # noqa: F811
    _signed_in(client)
    for body in (
        {"kind": "device", "name": "x"},  # devices come from the app login
        {"kind": "service", "name": ""},
        {"kind": "service", "name": "x", "scopes": ["root"]},
        {"kind": "service", "name": "x", "scopes": []},
    ):
        assert client.post("/api/v1/tokens", json=body, headers=CSRF).status_code == 422, body
    assert client.get("/api/v1/tokens?kind=nope").status_code == 422


def test_rename_and_revoke(client, oidc):  # noqa: F811
    _signed_in(client)
    token_id, token = make_token("service")
    renamed = client.patch(f"/api/v1/tokens/{token_id}", json={"name": "b2"}, headers=CSRF)
    assert renamed.json()["name"] == "b2"
    assert client.delete(f"/api/v1/tokens/{token_id}", headers=CSRF).status_code == 204
    assert actor_from_token(token) is None
    assert client.get("/api/v1/tokens").json()[0]["revoked_at"] is not None
    assert client.delete("/api/v1/tokens/999", headers=CSRF).status_code == 404


def test_token_management_needs_operate(client, oidc):  # noqa: F811
    assert client.get("/api/v1/tokens").status_code == 401
    _, producer = make_token("producer")
    assert client.get("/api/v1/tokens", headers=bearer(producer)).status_code == 403


def test_cli_token_round_trip(client, oidc, capsys):  # noqa: F811
    from app.cli import main

    assert main(["token", "create", "--kind", "service", "--name", "bot"]) == 0
    token = capsys.readouterr().out.strip()
    assert actor_from_token(token).label == "service:bot"
    assert main(["token", "list"]) == 0
    out = capsys.readouterr().out
    assert "bot" in out and token not in out and "active" in out
    token_id = int(out.split()[0])
    assert main(["token", "revoke", str(token_id)]) == 0
    assert actor_from_token(token) is None
    assert main(["token", "create", "--kind", "service", "--name", "x", "--scope", "root"]) == 2
