"""Login and the things a login creates (docs/notifications.md, F17).

Browsers sign in through the OIDC provider and get a `bf_session` cookie.
The Android app cannot do that inside its WebView (no passkeys, no password
manager), so it opens the login in the phone's browser and gets back a
one-time code by deep link, which it trades for a device token proving with
an S256 challenge that it started the dance (berserk's pattern).
"""

import html
import json
import logging
import re
import secrets
import time
from pathlib import Path

import httpx
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from joserfc.errors import JoseError
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.health import API_LEVEL
from app.auth.credentials import consume_code, mint_code, mint_token, random_secret, s256, sha256
from app.auth.deps import (
    BREAK_GLASS_SUB,
    CSRF_HEADER,
    SESSION_COOKIE,
    Actor,
    client_ip,
    current_actor,
    session_operates,
)
from app.config import settings
from app.db import session_scope
from app.models import AuthSession, Device, MachineToken
from app.notify import vapid

log = logging.getLogger(__name__)

router = APIRouter()

LOGIN_PATH = "/api/v1/auth/oidc/login"
CALLBACK_PATH = "/api/v1/auth/oidc/callback"
APP_REDIRECT = "dev.zurdi.bifrost://auth"
APP_CODE_TTL_S = 120
DANCE_COOKIE = "bf_oidc"
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")

_oauth: tuple[tuple, object] | None = None


def session_secret() -> str:
    """Signs the short-lived OIDC dance cookie. Configured, or generated once
    into the data dir so restarts don't break a login in progress."""
    if settings.session_secret:
        return settings.session_secret
    path = Path(settings.data_dir) / "session.key"
    if path.is_file():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    secret = random_secret()
    path.write_text(secret)
    path.chmod(0o600)
    return secret


def secure_cookies() -> bool:
    return settings.public_base.startswith("https://")


def _client():
    """The OAuth client, rebuilt when the settings change (tests do)."""
    global _oauth
    key = (
        settings.oidc_issuer,
        settings.oidc_client_id,
        settings.oidc_client_secret,
        settings.oidc_scopes,
    )
    if _oauth is None or _oauth[0] != key:
        oauth = OAuth()
        client = oauth.register(
            name="bifrost",
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret,
            server_metadata_url=(
                f"{settings.oidc_issuer.rstrip('/')}/.well-known/openid-configuration"
            ),
            client_kwargs={"scope": settings.oidc_scopes, "code_challenge_method": "S256"},
        )
        _oauth = (key, client)
    return _oauth[1]


def _require_oidc() -> None:
    if settings.control_mode != "oidc":
        raise HTTPException(status_code=404, detail="OIDC login is not configured")


def safe_next(value: str | None) -> str:
    """Only a path on this hub: never `//evil`, `/\\evil` or a full URL."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value


def _return_to_app(query: str) -> HTMLResponse:
    # A page, not a 302: Chrome may refuse to jump to another app without a
    # tap, and then the button is the way out.
    link = html.escape(f"{APP_REDIRECT}?{query}", quote=True)
    return HTMLResponse(
        f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>bifrost</title>
<style>
body{{margin:0;min-height:100dvh;display:grid;place-items:center;
background:#0b0d12;color:#e6e9ef;font-family:system-ui,sans-serif}}
a{{padding:14px 28px;border-radius:999px;background:#5b9cf5;color:#0b0d12;
font-weight:600;text-decoration:none}}
</style></head>
<body><a href="{link}">Volver a Bifrost</a>
<script>location.replace({json.dumps(f"{APP_REDIRECT}?{query}")})</script></body></html>""",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def set_session_cookie(response: Response, value: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        value,
        max_age=settings.session_ttl_d * 86_400,
        httponly=True,
        samesite="lax",
        secure=secure_cookies(),
        path="/",
    )


def create_session(
    request: Request, *, sub: str, username: str, display_name: str | None, groups: list[str]
) -> str:
    value = random_secret()
    now = int(time.time())
    with session_scope() as session:
        session.add(
            AuthSession(
                id_sha256=sha256(value),
                sub=sub,
                username=username,
                display_name=display_name,
                groups_json=json.dumps(groups),
                created_at=now,
                last_seen_at=now,
                expires_at=now + settings.session_ttl_d * 86_400,
                ip=client_ip(request),
                user_agent=(request.headers.get("user-agent") or "")[:300] or None,
            )
        )
    return value


def _groups_of(claims: dict) -> list[str]:
    value = claims.get(settings.oidc_groups_claim)
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(g) for g in value]
    return []


# ── OIDC ────────────────────────────────────────────────────────────────────


@router.get("/auth/oidc/login")
async def oidc_login(request: Request, next: str | None = None, app_challenge: str | None = None):
    _require_oidc()
    request.session.clear()
    if app_challenge is not None:
        if not _CHALLENGE.fullmatch(app_challenge):
            raise HTTPException(status_code=422, detail="invalid app_challenge")
        request.session["app_challenge"] = app_challenge
    else:
        request.session["next"] = safe_next(next)
    try:
        return await _client().authorize_redirect(request, f"{settings.public_base}{CALLBACK_PATH}")
    except (httpx.HTTPError, OAuthError) as exc:
        log.warning("OIDC provider unavailable: %s", exc)
        if app_challenge is not None:
            return _return_to_app("error=failed")
        return RedirectResponse("/?login_error=failed", status_code=303)


@router.get("/auth/oidc/callback")
async def oidc_callback(request: Request):
    _require_oidc()
    challenge = request.session.get("app_challenge")
    next_path = safe_next(request.session.get("next"))

    def failure(reason: str):
        if challenge is not None:
            return _return_to_app(f"error={reason}")
        return RedirectResponse(f"/?login_error={reason}", status_code=303)

    client = _client()
    try:
        token = await client.authorize_access_token(request)
        claims = dict(token.get("userinfo") or {})
        if not claims.get("sub") or settings.oidc_groups_claim not in claims:
            claims = {**claims, **dict(await client.userinfo(token=token))}
    except (httpx.HTTPError, OAuthError, JoseError) as exc:
        log.warning("OIDC login failed: %s", exc)
        return failure("failed")
    finally:
        request.session.clear()

    sub = str(claims.get("sub") or "")
    if not sub:
        return failure("failed")
    username = str(claims.get("preferred_username") or sub)
    groups = _groups_of(claims)
    if not session_operates(groups, sub):
        log.info("OIDC login refused for %s: not in an operator group", username)
        return failure("forbidden")

    if challenge is not None:
        with session_scope() as session:
            code = mint_code(
                session,
                "app_login",
                {"sub": sub, "username": username, "groups": groups, "challenge": challenge},
                APP_CODE_TTL_S,
            )
        return _return_to_app(f"code={code}")

    value = create_session(
        request,
        sub=sub,
        username=username,
        display_name=claims.get("name") if isinstance(claims.get("name"), str) else None,
        groups=groups,
    )
    response = RedirectResponse(next_path, status_code=303)
    set_session_cookie(response, value)
    return response


@router.get("/auth/break-glass")
def break_glass(request: Request, code: str):
    """Opened from a link `python -m app.cli login-link` printed inside the
    container: a shell on the host is the proof. For when the IdP is down
    and no session is left."""
    if settings.control_mode in ("off", "open"):
        raise HTTPException(status_code=404, detail="nothing to log in to")
    with session_scope() as session:
        payload = consume_code(session, code, "break_glass")
    if payload is None:
        return RedirectResponse("/?login_error=expired", status_code=303)
    log.warning("break-glass login from %s", client_ip(request))
    value = create_session(
        request, sub=BREAK_GLASS_SUB, username="break-glass", display_name=None, groups=[]
    )
    response = RedirectResponse("/", status_code=303)
    set_session_cookie(response, value)
    return response


# ── who am I ────────────────────────────────────────────────────────────────


def _me(actor: Actor | None) -> dict:
    mode = settings.control_mode
    if mode == "open":
        return {
            "kind": "open",
            "name": None,
            "owner": None,
            "can_operate": True,
            "mode": mode,
            "login_url": None,
        }
    return {
        "kind": actor.kind if actor else "none",
        "name": actor.name if actor else None,
        "owner": actor.owner if actor else None,
        "can_operate": bool(actor and actor.can_operate) and mode != "off",
        "mode": mode,
        "login_url": LOGIN_PATH if mode == "oidc" else None,
    }


@router.get("/auth/me")
def me(request: Request, response: Response) -> dict:
    actor = current_actor(request) if settings.control_mode != "open" else None
    # The SPA asks on every load: a good moment to give the cookie a fresh
    # Max-Age, matching the expiry the lookup just rolled.
    if actor is not None and actor.via == "cookie":
        set_session_cookie(response, request.cookies[SESSION_COOKIE])
    return _me(actor)


def _cookie_user(request: Request) -> Actor:
    actor = current_actor(request)
    if actor is None or actor.via != "cookie":
        raise HTTPException(status_code=401, detail="no browser session")
    if request.method != "GET" and request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status_code=403, detail="missing X-Bifrost-Request header")
    return actor


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> dict:
    actor = current_actor(request)
    if actor is not None and actor.via == "cookie":
        if request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(status_code=403, detail="missing X-Bifrost-Request header")
        with session_scope() as session:
            row = session.get(AuthSession, actor.session_id)
            if row is not None and row.revoked_at is None:
                row.revoked_at = int(time.time())
    elif actor is not None and actor.kind == "device" and actor.token_id is not None:
        # The app signing out: its token dies with it, and push stops.
        now = int(time.time())
        with session_scope() as session:
            token = session.get(MachineToken, actor.token_id)
            if token is not None and token.revoked_at is None:
                token.revoked_at = now
            device = session.scalar(select(Device).where(Device.token_id == actor.token_id))
            if device is not None:
                device.push_endpoint = device.push_p256dh = device.push_auth = None
                device.push_state = "none"
                device.push_updated_at = now
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"logout_url": settings.oidc_logout_url or None}


@router.get("/auth/sessions")
def list_sessions(request: Request, actor: Actor = Depends(_cookie_user)) -> list[dict]:
    """The signed-in user's live browser sessions, to close the forgotten ones."""
    now = int(time.time())
    with session_scope() as session:
        rows = session.scalars(
            select(AuthSession)
            .where(AuthSession.sub == actor.sub)
            .where(AuthSession.revoked_at.is_(None))
            .where(AuthSession.expires_at > now)
            .order_by(AuthSession.last_seen_at.desc())
        ).all()
        return [
            {
                "id": row.id_sha256[:16],
                "created_at": row.created_at,
                "last_seen_at": row.last_seen_at,
                "expires_at": row.expires_at,
                "ip": row.ip,
                "user_agent": row.user_agent,
                "current": row.id_sha256 == actor.session_id,
            }
            for row in rows
        ]


@router.delete("/auth/sessions/{session_id}", status_code=204)
def revoke_session(session_id: str, actor: Actor = Depends(_cookie_user)) -> Response:
    if not re.fullmatch(r"[0-9a-f]{16}", session_id):
        raise HTTPException(status_code=404, detail="session not found")
    with session_scope() as session:
        row = session.scalars(
            select(AuthSession)
            .where(AuthSession.sub == actor.sub)
            .where(AuthSession.id_sha256.startswith(session_id))
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="session not found")
        row.revoked_at = row.revoked_at or int(time.time())
    return Response(status_code=204)


# ── the Android app ─────────────────────────────────────────────────────────


class DeviceSession(BaseModel):
    code: str = Field(max_length=128)
    verifier: str = Field(min_length=43, max_length=128)
    name: str = Field(min_length=1, max_length=80)
    platform: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=80)
    app_version: str | None = Field(default=None, max_length=40)


@router.post("/devices/session")
def device_session(body: DeviceSession) -> dict:
    _require_oidc()
    with session_scope() as session:
        # Consumed first: a wrong verifier still burns the code.
        payload = consume_code(session, body.code, "app_login")
        valid = payload is not None and secrets.compare_digest(
            s256(body.verifier), str(payload.get("challenge", ""))
        )
        if not valid:
            session.commit()
            raise HTTPException(status_code=401, detail="login code invalid or expired")
        row, token = mint_token(
            session,
            kind="device",
            name=body.name,
            created_by=f"user:{payload['username']}",
            owner_sub=payload["sub"],
            owner_name=payload["username"],
        )
        session.flush()
        device = Device(
            token_id=row.id,
            platform=body.platform or "android",
            model=body.model,
            app_version=body.app_version,
        )
        session.add(device)
        session.flush()
        device_id = device.id
    return {
        "device_id": device_id,
        "token": token,
        "owner": {"sub": payload["sub"], "username": payload["username"]},
        "scopes": ["operate"],
        "hub": {
            "version": settings.hub_version,
            "api": API_LEVEL,
            "vapid_public_key": vapid.keys().public_key,
        },
    }
