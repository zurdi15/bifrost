"""DeliveryWorker: works the outbox (notification_deliveries) with retries.

Woken by kick() when the engine queues something, otherwise every
POLL_S. A delivery is claimed (pending → sending) before it is sent, so
two loops can never send it twice; rows left in `sending` by a crash go back
to pending at start.
"""

import asyncio
import contextlib
import json
import logging
import time

from sqlalchemy import select, update

from app.bus import EventBus
from app.db import session_scope
from app.models import Notification, NotificationDelivery
from app.notify import channels, inbox

logger = logging.getLogger("bifrost.notify")

POLL_S = 10.0
BATCH = 20
IN_FLIGHT = 4
BACKOFF_S = (30, 120, 600, 1800, 7200)
MAX_ATTEMPTS = len(BACKOFF_S) + 1
# A dismiss or a test push is only worth a quick second try (F19).
MAX_ATTEMPTS_EPHEMERAL = 2
ERROR_MAX = 300
SHRUNK_BODY = 500


def _short_error(exc: BaseException) -> str:
    text = str(exc) or exc.__class__.__name__
    return text[:ERROR_MAX]


class DeliveryWorker:
    def __init__(self, bus: EventBus | None = None) -> None:
        self._bus = bus
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        # The claim of the cycle in flight. It runs in a thread, which a
        # cancelled task does not stop: stop() waits for it.
        self._claiming: asyncio.Future[list[dict]] | None = None

    def kick(self) -> None:
        self._wake.set()

    async def start(self) -> None:
        await asyncio.to_thread(self._release_claims)
        self._task = asyncio.create_task(self._loop(), name="notify-delivery")

    async def stop(self) -> None:
        """Stop the loop; nothing it started claims anything afterwards.

        Cancelling the task does not stop a claim already running in its
        thread: left alone, it would take deliveries after stop() returned
        and leave them 'sending'. Wait for it, then hand back what it took."""
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        if self._claiming is not None and not self._claiming.done():
            with contextlib.suppress(Exception):
                await self._claiming
        await asyncio.to_thread(self._release_claims)

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("delivery cycle failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), POLL_S)
            self._wake.clear()

    # ── one cycle ─────────────────────────────────────────────────────────

    async def run_once(self, now: int | None = None) -> int:
        """Send what is due; returns how many deliveries were attempted."""
        async with self._lock:
            self._claiming = asyncio.ensure_future(
                asyncio.to_thread(self._claim_due, now or int(time.time()))
            )
            due = await asyncio.shield(self._claiming)
            if not due:
                return 0
            gate = asyncio.Semaphore(IN_FLIGHT)

            async def one(item: dict) -> None:
                async with gate:
                    await self._deliver(item)

            await asyncio.gather(*(one(item) for item in due))
            return len(due)

    def _release_claims(self) -> None:
        with session_scope() as session:
            session.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.status == "sending")
                .values(status="pending")
            )

    def _claim_due(self, now: int) -> list[dict]:
        claimed: list[dict] = []
        with session_scope() as session:
            rows = session.execute(
                select(NotificationDelivery, Notification)
                .outerjoin(Notification, Notification.id == NotificationDelivery.notification_id)
                .where(
                    NotificationDelivery.status == "pending",
                    NotificationDelivery.next_attempt_at <= now,
                )
                .order_by(NotificationDelivery.next_attempt_at, NotificationDelivery.id)
                .limit(BATCH)
            ).all()
            for delivery, notification in rows:
                result = session.execute(
                    update(NotificationDelivery)
                    .where(
                        NotificationDelivery.id == delivery.id,
                        NotificationDelivery.status == "pending",
                    )
                    .values(status="sending")
                )
                if result.rowcount != 1:
                    continue
                payload = json.loads(delivery.payload_json or "{}")
                if delivery.kind == "dismiss":
                    view = {"dismiss": payload.get("ids", [])}
                elif delivery.kind == "test":
                    view = {"test": payload}
                elif notification is not None:
                    view = inbox.view_of(notification)
                else:
                    continue  # its notification is gone (retention)
                claimed.append(
                    {
                        "id": delivery.id,
                        "kind": delivery.kind,
                        "channel": delivery.channel,
                        "target": delivery.target,
                        "attempts": delivery.attempts,
                        "view": view,
                    }
                )
        return claimed

    async def _deliver(self, item: dict) -> None:
        view = item["view"]
        try:
            try:
                await channels.send(item["channel"], item["target"], view)
            except channels.TooLarge:
                shrunk = {**view, "body": (view.get("body") or "")[:SHRUNK_BODY]}
                await channels.send(item["channel"], item["target"], shrunk)
        except asyncio.CancelledError:
            await asyncio.to_thread(self._finish, item, "pending", None, retry_now=True)
            raise
        except channels.Gone as exc:
            await asyncio.to_thread(self._finish, item, "gone", _short_error(exc))
            if exc.event is not None and self._bus is not None:
                self._bus.publish(*exc.event)
            return
        except Exception as exc:  # noqa: BLE001 — any failure is a retry
            error = _short_error(exc)
            attempts = item["attempts"] + 1
            logger.warning(
                "delivery %s via %s failed (attempt %d): %s",
                item["id"],
                item["channel"],
                attempts,
                error,
            )
            notification = item.get("kind", "notification") == "notification"
            if attempts >= (MAX_ATTEMPTS if notification else MAX_ATTEMPTS_EPHEMERAL):
                await asyncio.to_thread(self._finish, item, "failed", error, attempts=attempts)
                if self._bus is not None and notification:
                    self._bus.publish(
                        "notify.delivery_failed",
                        {
                            "notification_id": view["id"],
                            "channel": item["channel"],
                            "target": item["target"],
                            "attempts": attempts,
                            "error": error,
                            "title": view["title"],
                        },
                    )
            else:
                await asyncio.to_thread(
                    self._finish,
                    item,
                    "pending",
                    error,
                    attempts=attempts,
                    delay=BACKOFF_S[attempts - 1],
                )
            return
        await asyncio.to_thread(self._finish, item, "sent", None)

    def _finish(
        self,
        item: dict,
        status: str,
        error: str | None,
        *,
        attempts: int | None = None,
        delay: int = 0,
        retry_now: bool = False,
    ) -> None:
        now = int(time.time())
        values: dict = {"status": status}
        if status == "sent":
            values["sent_at"] = now
            values["attempts"] = item["attempts"] + 1
        if attempts is not None:
            values["attempts"] = attempts
        if error is not None:
            values["last_error"] = error
        if status == "pending" and not retry_now:
            values["next_attempt_at"] = now + delay
        with session_scope() as session:
            session.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.id == item["id"])
                .values(**values)
            )
