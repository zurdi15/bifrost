"""Web Push (F19): RFC 8030 delivery, RFC 8291 aes128gcm encryption, RFC
8292 VAPID — through pywebpush, berserk's call shape. The target is a
device id; the subscription comes from its `devices` row at send time, so a
revoked device or a renewed subscription is always honoured.

The push endpoint is a capability URL: nothing here logs more than its host.
"""

import asyncio
import base64
import hashlib
import json
import time
from urllib.parse import urlsplit

from pywebpush import WebPushException, webpush

from app.config import settings
from app.db import session_scope
from app.models import Device, MachineToken
from app.notify import vapid
from app.notify.channels import Gone, TooLarge

MAX_PAYLOAD = 3000  # bytes before encryption: the record must stay under 4096
TITLE_MAX = 120
SEND_TIMEOUT_S = 10

# channel → (TTL seconds, Urgency)
DELIVERY = {
    "alerts": (86_400, "high"),
    "deploys": (43_200, "normal"),
    "agents": (43_200, "normal"),
    "info": (3_600, "low"),
    "dismiss": (600, "low"),
    "test": (60, "normal"),
}


def topic_of(tag: str | None) -> str | None:
    """The relay replaces an undelivered message with the same Topic: a
    newer state of the same thing supersedes the older one."""
    if not tag:
        return None
    digest = hashlib.sha256(tag.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()[:32]


def _size(payload: dict) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())


def fit(payload: dict, limit: int = MAX_PAYLOAD) -> dict:
    """Cut `body` first (marking `truncated`), then `title`, until it fits."""
    if _size(payload) <= limit:
        return payload
    out = {**payload, "truncated": True}
    body = out.get("body") or ""
    lo, hi = 0, len(body)
    while lo < hi:  # the longest body prefix that fits
        mid = (lo + hi + 1) // 2
        if _size({**out, "body": body[:mid] + "…"}) <= limit:
            lo = mid
        else:
            hi = mid - 1
    out["body"] = body[:lo] + "…" if lo < len(body) else body
    if _size(out) > limit:
        out["body"] = ""
        out["title"] = (out.get("title") or "")[:TITLE_MAX]
    return out


def payload_of(view: dict) -> dict:
    """The v1 payload for one inbox notification (docs/notifications.md)."""
    return fit(
        {
            "v": 1,
            "type": "notification",
            "id": view["id"],
            "ts": view["ts"],
            "kind": view["topic"],
            "status": view["status"],
            "category": view["category"],
            "channel": view["channel"],
            "title": view["title"],
            "body": view.get("body") or "",
            "truncated": False,
            "project": view.get("project"),
            "host": view.get("host"),
            "tag": view.get("tag"),
            "url": view.get("url"),
            "actions": [{"id": a["id"], "label": a["label"]} for a in view.get("actions") or []],
        }
    )


def message_of(view: dict) -> tuple[dict, str, str | None]:
    """(payload, delivery class, tag) for whatever the outbox hands over."""
    if "dismiss" in view:
        return {"v": 1, "type": "dismiss", "ids": list(view["dismiss"])}, "dismiss", None
    if "test" in view:
        test = view["test"]
        payload = {"v": 1, "type": "test", "id": 0, "title": test["title"], "body": test["body"]}
        return payload, "test", None
    return payload_of(view), view.get("channel") or "info", view.get("tag")


def _subscription(device_id: int) -> dict:
    with session_scope() as session:
        row = session.get(Device, device_id)
        if row is None:
            raise Gone(f"device {device_id} no longer exists")
        token = session.get(MachineToken, row.token_id)
        if token is None or token.revoked_at is not None:
            raise Gone(f"device {device_id} was revoked")
        if row.push_state != "ok" or not row.push_endpoint:
            raise Gone(f"device {device_id} has no push subscription")
        return {
            "endpoint": row.push_endpoint,
            "keys": {"p256dh": row.push_p256dh, "auth": row.push_auth},
        }


def _mark_gone(device_id: int) -> dict:
    with session_scope() as session:
        row = session.get(Device, device_id)
        if row is None:
            return {"device_id": device_id}
        row.push_state = "gone"
        row.push_updated_at = int(time.time())
        token = session.get(MachineToken, row.token_id)
        return {
            "device_id": device_id,
            "device": token.name if token else None,
            "owner": token.owner_name if token else None,
        }


def _post(subscription: dict, data: str, ttl: int, headers: dict) -> None:
    keys = vapid.keys()
    webpush(
        subscription_info=subscription,
        data=data,
        vapid_private_key=str(keys.path),
        vapid_claims={"sub": settings.vapid_subject},
        ttl=ttl,
        headers=headers,
        timeout=SEND_TIMEOUT_S,
    )


async def send(target: str, view: dict) -> None:
    try:
        device_id = int(target)
    except ValueError as exc:
        raise Gone(f"push target {target!r} is not a device id") from exc
    subscription = await asyncio.to_thread(_subscription, device_id)
    payload, klass, tag = message_of(view)
    ttl, urgency = DELIVERY.get(klass, DELIVERY["info"])
    headers = {"Urgency": urgency}
    topic = topic_of(tag)
    if topic:
        headers["Topic"] = topic
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    host = urlsplit(subscription["endpoint"]).hostname or "?"
    try:
        await asyncio.to_thread(_post, subscription, data, ttl, headers)
    except WebPushException as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (404, 410):
            info = await asyncio.to_thread(_mark_gone, device_id)
            raise Gone(
                f"push subscription expired ({status} from {host})",
                event=("device.push_gone", info),
            ) from None
        if status == 413:
            raise TooLarge(f"413 from {host}") from None
        raise RuntimeError(f"push to {host} failed: HTTP {status}") from None
    except Exception as exc:  # network errors quote the URL: keep only the host
        raise RuntimeError(f"push to {host} failed: {type(exc).__name__}") from None
