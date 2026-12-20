"""Phones running the app (F19): their push subscription and the operator's
list. `/devices/me*` answers only to the device's own bfd_ token; the list
and the revoke need `operate` like any other write. The VAPID public key is
open: it is public by definition and the app needs it before subscribing.
"""

import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.auth.deps import Actor, current_actor, require_operate
from app.config import settings
from app.db import session_scope
from app.models import Device, MachineToken
from app.notify import dismiss, vapid
from app.notify.messages import locale_module

router = APIRouter(tags=["devices"])
open_router = APIRouter(tags=["devices"])


@open_router.get("/push/vapid")
def vapid_key() -> dict:
    return {"public_key": vapid.keys().public_key}


def require_device(request: Request) -> Actor:
    actor = current_actor(request)
    if actor is None:
        raise HTTPException(status_code=401, detail="device token required")
    if actor.kind != "device" or actor.token_id is None:
        raise HTTPException(status_code=403, detail="only the app's device token may do this")
    return actor


def _device_of(session, actor: Actor) -> Device:  # noqa: ANN001
    row = session.execute(
        select(Device).where(Device.token_id == actor.token_id)
    ).scalar_one_or_none()
    if row is None:  # a token minted before F19: give it its row now
        row = Device(token_id=actor.token_id, platform="android")
        session.add(row)
        session.flush()
    return row


def _endpoint_host(endpoint: str | None) -> str | None:
    return urlsplit(endpoint).hostname if endpoint else None


def _view(device: Device, token: MachineToken | None) -> dict:
    return {
        "id": device.id,
        "name": token.name if token else None,
        "owner": token.owner_name if token else None,
        "platform": device.platform,
        "model": device.model,
        "app_version": device.app_version,
        "push_state": device.push_state,
        # The endpoint is a capability URL: only its host leaves the hub.
        "push_host": _endpoint_host(device.push_endpoint),
        "push_updated_at": device.push_updated_at,
        "created_at": token.created_at if token else None,
        "last_used_at": token.last_used_at if token else None,
        "revoked_at": token.revoked_at if token else None,
    }


@router.get("/devices/me")
def me(actor: Actor = Depends(require_device)) -> dict:
    with session_scope() as session:
        device = _device_of(session, actor)
        return _view(device, session.get(MachineToken, device.token_id))


class PushSubscription(BaseModel):
    endpoint: str = Field(max_length=2000)
    p256dh: str = Field(min_length=16, max_length=200)
    auth: str = Field(min_length=8, max_length=64)
    app_version: str | None = Field(default=None, max_length=40)

    @field_validator("endpoint")
    @classmethod
    def https_only(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "https" and not (settings.dev and parts.scheme == "http"):
            raise ValueError("endpoint must be an https URL")
        if not parts.hostname:
            raise ValueError("endpoint needs a host")
        return value


@router.put("/devices/me/push", status_code=204)
def set_push(body: PushSubscription, actor: Actor = Depends(require_device)) -> Response:
    with session_scope() as session:
        device = _device_of(session, actor)
        device.push_endpoint = body.endpoint
        device.push_p256dh = body.p256dh
        device.push_auth = body.auth
        device.push_state = "ok"
        device.push_updated_at = int(time.time())
        if body.app_version:
            device.app_version = body.app_version
    return Response(status_code=204)


@router.delete("/devices/me/push", status_code=204)
def clear_push(actor: Actor = Depends(require_device)) -> Response:
    with session_scope() as session:
        device = _device_of(session, actor)
        device.push_endpoint = device.push_p256dh = device.push_auth = None
        device.push_state = "none"
        device.push_updated_at = int(time.time())
    return Response(status_code=204)


@router.post("/devices/me/test", status_code=202)
def test_push(request: Request, actor: Actor = Depends(require_device)) -> dict:
    with session_scope() as session:
        device = _device_of(session, actor)
        if device.push_state != "ok":
            raise HTTPException(status_code=409, detail="this device has no push subscription")
        device_id = device.id
    title, body = locale_module(settings.notify_locale).TEST_PUSH
    dismiss.queue_test(device_id, title, body)
    request.app.state.delivery.kick()
    return {"queued": True}


@router.get("/devices")
def list_devices(_: Actor = Depends(require_operate)) -> list[dict]:
    with session_scope() as session:
        rows = session.execute(
            select(Device, MachineToken)
            .join(MachineToken, MachineToken.id == Device.token_id)
            .order_by(MachineToken.revoked_at.is_not(None), Device.id.desc())
        ).all()
        return [_view(device, token) for device, token in rows]


@router.delete("/devices/{device_id}", status_code=204)
def revoke_device(device_id: int, _: Actor = Depends(require_operate)) -> Response:
    """Revokes the device's token (it can no longer authenticate) and drops
    its subscription (push stops at once)."""
    now = int(time.time())
    with session_scope() as session:
        device = session.get(Device, device_id)
        if device is None:
            raise HTTPException(status_code=404, detail="no such device")
        token = session.get(MachineToken, device.token_id)
        if token is not None and token.revoked_at is None:
            token.revoked_at = now
        device.push_endpoint = device.push_p256dh = device.push_auth = None
        device.push_state = "none"
        device.push_updated_at = now
    return Response(status_code=204)
