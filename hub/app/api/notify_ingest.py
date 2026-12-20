"""External producers (docs/notifications.md, F18): anything holding a token
with the `notify` scope — a CI job, a backup script, an AI agent finishing a
task — posts its own notification. It lands in the inbox like any other and
the alert rules route it (`notify.external`, or `*`) to the phones, ntfy…

The producer writes the text; it never attaches actions: buttons that act on
the homelab only ever come from the hub's own catalogue.
"""

import asyncio
import json
import re
import threading
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.auth.deps import Actor, actor_from_token, bearer_of, client_ip
from app.config import settings
from app.db import session_scope
from app.models import Notification
from app.notify import inbox

router = APIRouter()

MAX_BYTES = 16 * 1024
IDEMPOTENCY_TTL_S = 24 * 3600
RATE_PER_MIN = 30
BURST = 10
_TAG = re.compile(r"[A-Za-z0-9:._/-]{1,120}")


class Produced(BaseModel):
    model_config = ConfigDict(extra="ignore")  # forward-compatible; `actions` never read

    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=4000)
    status: Literal["ok", "fail", "warn", "info", "ask"] = "ok"
    project: str | None = Field(default=None, max_length=80)
    host: str | None = Field(default=None, max_length=80)
    url: str | None = Field(default=None, max_length=2000)
    tag: str | None = None
    category: Literal["agent", "deploy", "system"] = "agent"
    source: str | None = Field(default=None, max_length=60)

    @field_validator("title")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if "\n" in value or "\r" in value:
            raise ValueError("title must be a single line")
        if not value.strip():
            raise ValueError("title must not be blank")
        return value.strip()

    @field_validator("body")
    @classmethod
    def _plain(cls, value: str) -> str:
        return value.replace("\r", "")

    @field_validator("url")
    @classmethod
    def _http_only(cls, value: str | None) -> str | None:
        if value is not None and not re.match(r"https?://[^\s]+$", value, re.IGNORECASE):
            raise ValueError("url must be http or https")
        return value

    @field_validator("tag")
    @classmethod
    def _tag(cls, value: str | None) -> str | None:
        if value is not None and not _TAG.fullmatch(value):
            raise ValueError("tag must match [A-Za-z0-9:._/-]{1,120}")
        return value


class _Bucket:
    """Per token: RATE_PER_MIN refill, BURST deep. In memory: a restart
    forgiving a producer is fine."""

    def __init__(self) -> None:
        self._state: dict[int, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def take(self, key: int, now: float | None = None) -> float:
        """0 when allowed, else seconds until the next token."""
        now = time.monotonic() if now is None else now
        rate = RATE_PER_MIN / 60
        with self._lock:
            tokens, last = self._state.get(key, (float(BURST), now))
            tokens = min(float(BURST), tokens + (now - last) * rate)
            if tokens >= 1:
                self._state[key] = (tokens - 1, now)
                return 0.0
            self._state[key] = (tokens, now)
            return (1 - tokens) / rate


bucket = _Bucket()


def _producer(request: Request) -> Actor:
    token = bearer_of(request)
    actor = actor_from_token(token, client_ip(request)) if token else None
    if actor is None:
        raise HTTPException(status_code=401, detail="a producer token is required")
    if "notify" not in actor.scopes:
        raise HTTPException(status_code=403, detail="this token cannot notify")
    return actor


def _answer(row_id: int, status_code: int) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"id": row_id, "url": f"{settings.public_base}/inbox/{row_id}"},
    )


@router.post("/notify", status_code=201)
async def notify(request: Request) -> JSONResponse:
    actor = await asyncio.to_thread(_producer, request)
    raw = await request.body()
    if len(raw) > MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"body over {MAX_BYTES} bytes")
    try:
        body = Produced.model_validate_json(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"]) or "body"
        raise HTTPException(status_code=422, detail=f"{field}: {first['msg']}") from exc

    key = request.headers.get("idempotency-key")
    if key is not None and not 1 <= len(key) <= 64:
        raise HTTPException(status_code=422, detail="Idempotency-Key: 1 to 64 characters")

    assert actor.token_id is not None
    wait = bucket.take(actor.token_id)
    if wait > 0:
        raise HTTPException(
            status_code=429,
            detail="too many notifications from this token",
            headers={"Retry-After": str(max(1, round(wait)))},
        )

    created = await asyncio.to_thread(_store, actor, body, key)
    row_id, summary, fresh = created
    if fresh:
        bus = request.app.state.bus
        bus.publish("notify.created", summary)
        bus.publish(
            "notify.external",
            {
                "notification_id": row_id,
                "status": body.status,
                "category": body.category,
                "project": body.project,
                "host": body.host,
                "tag": body.tag,
                "source": body.source or actor.name,
            },
        )
    return _answer(row_id, 201 if fresh else 200)


def _store(actor: Actor, body: Produced, key: str | None) -> tuple[int, dict, bool]:
    now = int(time.time())
    with session_scope() as session:
        if key is not None:
            existing = session.scalars(
                select(Notification)
                .where(Notification.producer_id == actor.token_id)
                .where(Notification.idempotency_key == key)
            ).first()
            if existing is not None:
                if existing.ts >= now - IDEMPOTENCY_TTL_S:
                    return existing.id, inbox.summary_of(existing), False
                existing.idempotency_key = None  # stale: the key is free again
                session.flush()
        row = Notification(
            ts=now,
            source="producer",
            topic="notify.external",
            status=body.status,
            category=body.category,
            title=body.title,
            body=body.body,
            project=body.project,
            host=body.host,
            url=body.url,
            tag=body.tag,
            actions_json="[]",
            data_json=json.dumps({"producer": actor.name, "source": body.source}),
            producer_id=actor.token_id,
            source_name=body.source or actor.name,
            idempotency_key=key,
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError:
            # Two retries racing with one key: the other one won.
            session.rollback()
            existing = session.scalars(
                select(Notification)
                .where(Notification.producer_id == actor.token_id)
                .where(Notification.idempotency_key == key)
            ).one()
            return existing.id, inbox.summary_of(existing), False
        return row.id, inbox.summary_of(row), True
