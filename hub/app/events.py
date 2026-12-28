import asyncio
import json
import logging
import time

from sqlalchemy import delete, select

from app.bus import EventBus
from app.config import settings
from app.db import session_scope
from app.models import DbEvent, Node
from app.notify import catalog

logger = logging.getLogger("bifrost.events")

# Topics worth keeping in the timeline, and their severity, come from the
# notification catalogue (docs/notifications.md). Live metric frames are never
# persisted here — they go to metrics.db.
PERSISTED_TOPICS = catalog.PERSISTED_TOPICS

RETENTION_CHECK_S = 3600
# SQLite has one writer: a backlog goes in short transactions, with a pause
# for whoever is waiting to write.
PURGE_BATCH = 5000
PURGE_PAUSE_S = 0.25


def _severity(topic: str, data: dict) -> str:
    return catalog.severity(topic, data)


def _record_sync(topic: str, data: dict, ts: int) -> None:
    with session_scope() as session:
        node_id = None
        if "uuid" in data:
            node = session.scalar(select(Node).where(Node.uuid == data["uuid"]))
            node_id = node.id if node else None
        session.add(
            DbEvent(
                ts=ts,
                kind=topic,
                severity=_severity(topic, data),
                node_id=node_id,
                subject=data.get("uuid") or data.get("subject"),
                payload_json=json.dumps(data),
            )
        )


async def events_recorder(bus: EventBus, queue: asyncio.Queue | None = None) -> None:
    """EventBus subscriber persisting the timeline. Runs for the app's lifetime."""
    queue = queue or bus.subscribe()
    try:
        while True:
            event = await queue.get()
            if event.topic not in PERSISTED_TOPICS:
                continue
            try:
                await asyncio.to_thread(_record_sync, event.topic, event.data, event.ts)
            except Exception:
                logger.exception("failed to record event %s", event.topic)
    finally:
        bus.unsubscribe(queue)


def purge_batch(now: int | None = None) -> int:
    """Delete the oldest expired events, at most PURGE_BATCH of them."""
    if settings.events_retention_d <= 0:
        return 0
    cutoff = (now or int(time.time())) - settings.events_retention_d * 86400
    oldest = select(DbEvent.id).where(DbEvent.ts < cutoff).order_by(DbEvent.ts).limit(PURGE_BATCH)
    with session_scope() as session:
        result = session.execute(
            delete(DbEvent).where(DbEvent.id.in_(oldest)),
            execution_options={"synchronize_session": False},
        )
        return result.rowcount or 0


async def purge() -> int:
    """Delete every expired event, batch by batch."""
    total = 0
    while removed := await asyncio.to_thread(purge_batch):
        total += removed
        await asyncio.sleep(PURGE_PAUSE_S)
    return total


async def retention_loop() -> None:
    await asyncio.sleep(60)
    while True:
        try:
            removed = await purge()
            if removed:
                logger.info("events retention: removed %d row(s)", removed)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("events retention failed")
        await asyncio.sleep(RETENTION_CHECK_S)
