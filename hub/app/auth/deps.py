"""Who is asking, and may they write (docs/notifications.md, F17).

Reading never asks. Writing needs an actor with the `operate` scope, found
in this order: a bearer machine token (bfd_/bfs_; bfp_ producers can only
notify), the browser's session cookie, the deprecated operator key. The
control mode decides whether any of that applies:

- off  → the control plane does not exist (404),
- open → anyone writes (BIFROST_CONTROL=open, a trusted LAN),
- key  → the operator key or a machine token (no OIDC configured),
- oidc → a signed-in user or a machine token; the key still works, warned.
"""

import asyncio
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.requests import HTTPConnection

from app.auth.credentials import KIND_OF_PREFIX, sha256
from app.config import settings
from app.db import session_scope
from app.models import AuthSession, MachineToken

log = logging.getLogger(__name__)

OPERATOR_HEADER = "x-bifrost-operator"
CSRF_HEADER = "x-bifrost-request"
SESSION_COOKIE = "bf_session"
BREAK_GLASS_SUB = "break-glass"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# last_used / last_seen are written at most this often: SQLite, one writer.
TOUCH_EVERY_S = 60


@dataclass
class Actor:
    kind: str  # user | device | service | producer | operator-key | open
    name: str
    scopes: list[str] = field(default_factory=list)
    sub: str | None = None
    owner: str | None = None
    via: str = "none"  # bearer | cookie | key | open
    token_id: int | None = None  # the machine token behind a bearer actor
    session_id: str | None = None  # sha256 of the cookie, for logout

    @property
    def can_operate(self) -> bool:
        return "operate" in self.scopes

    @property
    def label(self) -> str:
        """How the timeline and the notifications name the requester."""
        if self.kind == "user":
            return f"user:{self.name}"
        if self.kind == "device":
            return f"user:{self.owner} ({self.name})" if self.owner else f"device:{self.name}"
        if self.kind in ("service", "producer"):
            return f"{self.kind}:{self.name}"
        return self.kind


def client_ip(request: HTTPConnection) -> str | None:
    """The requester as the timeline shows it: the first X-Forwarded-For hop
    when a proxy (the gateway) is in front, else the socket peer."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None


def session_operates(groups: list[str], sub: str) -> bool:
    """Checked on every request, not only at login: removing a group from
    BIFROST_OIDC_OPERATOR_GROUPS takes effect without revoking sessions."""
    wanted = settings.operator_groups
    return sub == BREAK_GLASS_SUB or not wanted or any(g in wanted for g in groups)


# ── lookups ─────────────────────────────────────────────────────────────────


def actor_from_token(token: str, ip: str | None = None) -> Actor | None:
    kind = KIND_OF_PREFIX.get(token[:4])
    if kind is None:
        return None
    now = int(time.time())
    with session_scope() as session:
        row = session.query(MachineToken).filter_by(token_sha256=sha256(token)).one_or_none()
        if row is None or row.kind != kind or row.revoked_at is not None:
            return None
        if row.expires_at is not None and row.expires_at <= now:
            return None
        if kind == "device":
            last = row.last_used_at or row.created_at
            if now - last > settings.device_idle_d * 86_400:
                return None
        if row.last_used_at is None or now - row.last_used_at >= TOUCH_EVERY_S:
            row.last_used_at = now
            row.last_used_ip = ip
        return Actor(
            kind=kind,
            name=row.name,
            scopes=json.loads(row.scopes_json or "[]"),
            sub=row.owner_sub,
            owner=row.owner_name,
            via="bearer",
            token_id=row.id,
        )


def actor_from_cookie(value: str) -> Actor | None:
    """The session behind a bf_session cookie; rolls its expiry."""
    now = int(time.time())
    sid = sha256(value)
    with session_scope() as session:
        row = session.get(AuthSession, sid)
        if row is None or row.revoked_at is not None or row.expires_at <= now:
            return None
        if now - row.last_seen_at >= TOUCH_EVERY_S:
            row.last_seen_at = now
            row.expires_at = now + settings.session_ttl_d * 86_400
        groups = json.loads(row.groups_json or "[]")
        return Actor(
            kind="user",
            name=row.username,
            scopes=["operate"] if session_operates(groups, row.sub) else [],
            sub=row.sub,
            via="cookie",
            session_id=sid,
        )


_key_warned = False


def actor_from_key(key: str | None) -> Actor | None:
    global _key_warned
    if not key or not settings.operator_key:
        return None
    if not secrets.compare_digest(key, settings.operator_key):
        return None
    if settings.control_mode == "oidc" and not _key_warned:
        _key_warned = True
        log.warning("operator key used: deprecated, create a service token instead")
    return Actor(kind="operator-key", name="operator-key", scopes=["operate"], via="key")


# A browser or WebView cannot set headers on a WebSocket: the app offers the
# subprotocols ["bifrost.bearer", "<token>"] and the hub picks the first.
WS_BEARER = "bifrost.bearer"


def ws_subprotocols(conn: HTTPConnection) -> list[str]:
    header = conn.headers.get("sec-websocket-protocol", "")
    return [part.strip() for part in header.split(",") if part.strip()]


def ws_subprotocol(conn: HTTPConnection) -> str | None:
    """The subprotocol to accept with: bifrost.bearer when offered."""
    return WS_BEARER if WS_BEARER in ws_subprotocols(conn) else None


def bearer_of(conn: HTTPConnection) -> str | None:
    header = conn.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    if conn.scope.get("type") == "websocket":
        offered = ws_subprotocols(conn)
        if WS_BEARER in offered:
            index = offered.index(WS_BEARER)
            if index + 1 < len(offered):
                return offered[index + 1]
    return None


def current_actor(conn: HTTPConnection) -> Actor | None:
    """Whoever the request proves to be, or None. A bearer token, when sent,
    is the whole answer: a bad one is not rescued by a cookie."""
    token = bearer_of(conn)
    if token is not None:
        return actor_from_token(token, client_ip(conn))
    cookie = conn.cookies.get(SESSION_COOKIE)
    if cookie:
        actor = actor_from_cookie(cookie)
        if actor is not None:
            return actor
    return actor_from_key(conn.headers.get(OPERATOR_HEADER))


# ── FastAPI dependencies ────────────────────────────────────────────────────


OPEN_ACTOR = Actor(kind="open", name="open", scopes=["operate", "notify"], via="open")


def require_operate(request: Request) -> Actor:
    mode = settings.control_mode
    if mode == "off":
        raise HTTPException(status_code=404, detail="control plane disabled")
    if mode == "open":
        return OPEN_ACTOR
    actor = current_actor(request)
    if actor is None:
        raise HTTPException(status_code=401, detail="login required")
    # A browser sends cookies on cross-site form posts; it cannot add a
    # custom header to them. The SPA adds this one to every request.
    if (
        actor.via == "cookie"
        and request.method not in SAFE_METHODS
        and request.headers.get(CSRF_HEADER) != "1"
    ):
        raise HTTPException(status_code=403, detail="missing X-Bifrost-Request header")
    if not actor.can_operate:
        raise HTTPException(status_code=403, detail="this identity cannot operate")
    return actor


def require_operate_if_identity(request: Request) -> Actor | None:
    """Alert rules (N12): gated only once the hub has logins; before that
    they stay as open as they always were."""
    if settings.control_mode != "oidc":
        return None
    return require_operate(request)


def read_open() -> bool:
    """Without OIDC the dashboard is readable by whoever reaches it (the
    network is the protection); with OIDC only BIFROST_PUBLIC_READ says so."""
    return settings.control_mode != "oidc" or settings.public_read


def require_member(request: Request) -> Actor | None:
    """Every API router but login, health and producer ingest: with OIDC,
    Bifrost behaves like any other service — reading and writing both need
    a signed-in user or a machine token that may operate. Producer tokens
    only notify; they read nothing. Without OIDC nothing changes here (the
    control endpoints keep their own gate)."""
    if settings.control_mode != "oidc":
        return None
    if request.method in SAFE_METHODS and settings.public_read:
        return None
    return require_operate(request)


def handshake_actor(conn: HTTPConnection) -> Actor | None:
    """Who opens a read-only socket (/api/ws/ui, action logs): a bearer
    token in the handshake (the app), or the session cookie from the hub's
    own Origin (the browser)."""
    token = bearer_of(conn)
    if token is not None:
        return actor_from_token(token, client_ip(conn))
    cookie = conn.cookies.get(SESSION_COOKIE)
    origin = conn.headers.get("origin")
    if cookie and origin and origin == public_origin():
        return actor_from_cookie(cookie)
    return None


async def socket_allowed(conn: HTTPConnection) -> bool:
    if read_open():
        return True
    actor = await asyncio.to_thread(handshake_actor, conn)
    return actor is not None and actor.can_operate


def stamp(params: dict, actor: Actor | None) -> dict:
    """`requested_by` comes from the actor, never from the client — except a
    service, which may say on whose behalf it acts (`service:bot · telegram:
    alice`); the open mode, which has no identity of its own; and the
    deprecated operator key, whose clients keep naming themselves as they
    always did until they move to a service token."""
    out = dict(params)
    claimed = out.pop("requested_by", None)
    claimed = claimed if isinstance(claimed, str) and claimed.strip() else None
    if actor is None or actor.kind == "open":
        if claimed:
            out["requested_by"] = claimed
        return out
    if actor.kind == "operator-key":
        out["requested_by"] = claimed or actor.label
        return out
    out["requested_by"] = (
        f"{actor.label} · {claimed}" if actor.kind == "service" and claimed else actor.label
    )
    return out


# ── WebSockets (logs, exec) ─────────────────────────────────────────────────


def public_origin() -> str | None:
    if not settings.public_base:
        return None
    parts = urlsplit(settings.public_base)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def ws_actor(conn: HTTPConnection, first: dict) -> Actor | None:
    """The first frame may carry `{"token": "bf…"}` (the app) or the legacy
    `{"operator": key}`. The session cookie counts only when the handshake's
    Origin is the hub's own: browsers send cookies on cross-site WebSocket
    handshakes, so without this check any page could open a terminal."""
    if settings.control_mode == "open":
        return OPEN_ACTOR
    token = first.get("token")
    if not (isinstance(token, str) and token):
        token = bearer_of(conn)  # offered as a subprotocol (the app)
    if isinstance(token, str) and token:
        return actor_from_token(token, client_ip(conn))
    cookie = conn.cookies.get(SESSION_COOKIE)
    origin = conn.headers.get("origin")
    if cookie and origin and origin == public_origin():
        actor = actor_from_cookie(cookie)
        if actor is not None:
            return actor
    operator = first.get("operator")
    return actor_from_key(operator if isinstance(operator, str) else None)
