"""Reading on one screen clears the others (F19): every `notify.read` becomes
one `dismiss` push per device with a live subscription. Not the rules
engine's job — it never sees notify.* — and not a per-notification delivery:
the ids travel in the delivery's payload."""

import asyncio
import json
import logging
import time
from collections.abc import Callable

from app.alerts.engine import push_devices
from app.bus import Event, EventBus
from app.db import session_scope
from app.models import NotificationDelivery

logger = logging.getLogger("bifrost.notify")

MAX_IDS = 200  # a "mark all read" of thousands still fits one push


def queue_dismiss(ids: list[int]) -> int:
    """Insert the dismiss deliveries; returns how many."""
    ids = [int(i) for i in ids][:MAX_IDS]
    if not ids:
        return 0
    now = int(time.time())
    with session_scope() as session:
        devices = push_devices(session)
        for device in devices:
            session.add(
                NotificationDelivery(
                    notification_id=None,
                    kind="dismiss",
                    payload_json=json.dumps({"ids": ids}),
                    channel="push",
                    target=device,
                    status="pending",
                    next_attempt_at=now,
                    created_at=now,
                )
            )
        return len(devices)


def queue_test(device_id: int, title: str, body: str) -> None:
    now = int(time.time())
    with session_scope() as session:
        session.add(
            NotificationDelivery(
                notification_id=None,
                kind="test",
                payload_json=json.dumps({"title": title, "body": body}),
                channel="push",
                target=str(device_id),
                status="pending",
                next_attempt_at=now,
                created_at=now,
            )
        )


async def dismiss_subscriber(
    bus: EventBus,
    kick: Callable[[], None],
    queue: asyncio.Queue[Event] | None = None,
) -> None:
    queue = queue or bus.subscribe()
    try:
        while True:
            event = await queue.get()
            if event.topic != "notify.read":
                continue
            try:
                if await asyncio.to_thread(queue_dismiss, list(event.data.get("ids") or [])):
                    kick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("queueing dismiss pushes failed")
    finally:
        bus.unsubscribe(queue)
