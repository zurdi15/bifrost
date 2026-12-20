"""Helpers for the identity tests (F17): an OIDC-configured hub, sessions
and tokens made straight in the database, and a fake provider."""

import json
import time

import pytest
from authlib.integrations.starlette_client import OAuthError, StarletteOAuth2App
from fastapi.responses import RedirectResponse

from app.auth.credentials import mint_token, random_secret, sha256
from app.config import settings
from app.db import session_scope
from app.models import AuthSession

PUBLIC = "http://testserver"
CSRF = {"X-Bifrost-Request": "1"}


@pytest.fixture
def oidc(monkeypatch):
    monkeypatch.setattr(settings, "oidc_issuer", "https://sso.example.com")
    monkeypatch.setattr(settings, "oidc_client_id", "bifrost")
    monkeypatch.setattr(settings, "oidc_client_secret", "x")
    monkeypatch.setattr(settings, "public_url", PUBLIC)
    monkeypatch.setattr(settings, "oidc_operator_groups", "")


# Headers of the identity that operates in tests (filled by `operator`).
OP: dict[str, str] = {}


@pytest.fixture
def operator(client, oidc, monkeypatch):
    """Writes need an identity: an OIDC hub that still lets anyone read, and a
    service token that operates. Yields the token; OP carries its header."""
    monkeypatch.setattr(settings, "public_read", True)
    _, token = make_token("service", name="tests")
    OP.clear()
    OP.update(bearer(token))
    yield token
    OP.clear()


def make_session(
    username: str = "alice",
    groups: list[str] | None = None,
    *,
    sub: str | None = None,
    expires_in: int = 86_400,
    revoked: bool = False,
) -> str:
    value = random_secret()
    now = int(time.time())
    with session_scope() as session:
        session.add(
            AuthSession(
                id_sha256=sha256(value),
                sub=sub or f"sub-{username}",
                username=username,
                groups_json=json.dumps(groups or []),
                created_at=now,
                last_seen_at=now,
                expires_at=now + expires_in,
                revoked_at=now if revoked else None,
            )
        )
    return value


def make_token(kind: str = "service", name: str = "bot", **kwargs) -> tuple[int, str]:
    with session_scope() as session:
        row, token = mint_token(session, kind=kind, name=name, created_by="test", **kwargs)
        return row.id, token


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def fake_provider(monkeypatch, claims: dict | None = None, error: str | None = None) -> dict:
    """Stands in for the IdP: authorize redirects nowhere real, the token
    exchange answers `claims` (or fails), userinfo adds nothing."""
    seen: dict = {}

    async def authorize_redirect(self, request, redirect_uri, **kwargs):
        seen["redirect_uri"] = redirect_uri
        return RedirectResponse("https://sso.example.com/authorize")

    async def authorize_access_token(self, request, **kwargs):
        if error:
            raise OAuthError(error=error)
        return {"access_token": "x", "userinfo": dict(claims or {})}

    async def userinfo(self, **kwargs):
        return {}

    monkeypatch.setattr(StarletteOAuth2App, "authorize_redirect", authorize_redirect)
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", authorize_access_token)
    monkeypatch.setattr(StarletteOAuth2App, "userinfo", userinfo)
    return seen


def callback(client):
    return client.get("/api/v1/auth/oidc/callback?code=c&state=s", follow_redirects=False)
