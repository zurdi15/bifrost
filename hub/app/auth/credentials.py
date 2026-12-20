"""The secrets identity stores: machine tokens, session cookies, one-time
codes. Each is 32 random bytes shown once; the database keeps only sha256."""

import base64
import hashlib
import json
import secrets as _secrets  # stdlib
import time

from sqlalchemy.orm import Session

from app.models import MachineToken, OneTimeCode

TOKEN_PREFIX = {"device": "bfd_", "service": "bfs_", "producer": "bfp_"}
KIND_OF_PREFIX = {prefix: kind for kind, prefix in TOKEN_PREFIX.items()}
DEFAULT_SCOPES = {"device": ["operate"], "service": ["operate"], "producer": ["notify"]}
SCOPES = ("operate", "notify")


def random_secret() -> str:
    return _secrets.token_urlsafe(32)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def s256(verifier: str) -> str:
    """PKCE's S256: base64url(sha256(verifier)) without padding."""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def mint_token(
    session: Session,
    *,
    kind: str,
    name: str,
    created_by: str,
    scopes: list[str] | None = None,
    owner_sub: str | None = None,
    owner_name: str | None = None,
) -> tuple[MachineToken, str]:
    """A new token row and the token itself (the only time it exists in clear)."""
    if kind not in TOKEN_PREFIX:
        raise ValueError(f"unknown token kind {kind!r}")
    chosen = list(dict.fromkeys(scopes if scopes is not None else DEFAULT_SCOPES[kind]))
    unknown = [s for s in chosen if s not in SCOPES]
    if unknown or not chosen:
        raise ValueError(f"scopes must be a non-empty subset of {list(SCOPES)}")
    body = random_secret()
    token = TOKEN_PREFIX[kind] + body
    row = MachineToken(
        kind=kind,
        name=name,
        token_sha256=sha256(token),
        prefix=body[:8],
        scopes_json=json.dumps(chosen),
        owner_sub=owner_sub,
        owner_name=owner_name,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row, token


def serialize_token(row: MachineToken) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "name": row.name,
        "prefix": f"{TOKEN_PREFIX.get(row.kind, '')}{row.prefix}",
        "scopes": json.loads(row.scopes_json or "[]"),
        "owner_name": row.owner_name,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "last_used_at": row.last_used_at,
        "last_used_ip": row.last_used_ip,
        "expires_at": row.expires_at,
        "revoked_at": row.revoked_at,
    }


def mint_code(session: Session, purpose: str, payload: dict, ttl_s: int) -> str:
    code = random_secret()
    session.add(
        OneTimeCode(
            code_sha256=sha256(code),
            purpose=purpose,
            payload_json=json.dumps(payload),
            expires_at=int(time.time()) + ttl_s,
        )
    )
    session.flush()
    return code


def consume_code(session: Session, code: str, purpose: str) -> dict | None:
    """The code's payload, once. A code is spent by any attempt to use it,
    even one that fails a later check (a wrong verifier burns it)."""
    row = session.get(OneTimeCode, sha256(code))
    if row is None or row.purpose != purpose or row.used_at is not None:
        return None
    now = int(time.time())
    row.used_at = now
    if row.expires_at < now:
        return None
    return json.loads(row.payload_json or "{}")
