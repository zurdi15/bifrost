"""Inbox rows: create, serialize, mark read/archived, retention."""

import asyncio
import json
import logging
import time

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.db import session_scope
from app.models import Notification, NotificationDelivery
from app.notify import catalog
from app.notify.render import Rendered

logger = logging.getLogger("bifrost.notify")

RETENTION_CHECK_S = 3600


def create(
    session: Session,
    rendered: Rendered,
    *,
    source: str,
    data: dict,
    ts: int | None = None,
    event_seq: int | None = None,
) -> Notification:
    row = Notification(
        ts=ts or int(time.time()),
        source=source,
        topic=rendered.topic,
        event_seq=event_seq,
        status=rendered.status,
        category=rendered.category,
        title=rendered.title,
        body=rendered.body,
        project=rendered.project,
        host=rendered.host,
        url=rendered.url,
        tag=rendered.tag,
        actions_json=json.dumps(rendered.actions),
        data_json=json.dumps(data, default=str),
    )
    session.add(row)
    session.flush()
    return row


def summary_of(row: Notification) -> dict:
    """What `notify.created` carries: enough for a list row and a badge."""
    return {
        "id": row.id,
        "ts": row.ts,
        "status": row.status,
        "category": row.category,
        "channel": catalog.channel_of(row.status, row.category),
        "title": row.title,
        "project": row.project,
        "host": row.host,
        "tag": row.tag,
    }


def view_of(row: Notification) -> dict:
    """The full notification, as the API serves it and channels receive it."""
    return {
        "id": row.id,
        "ts": row.ts,
        "source": row.source,
        "topic": row.topic,
        "status": row.status,
        "severity": catalog.severity_of_status(row.status),
        "category": row.category,
        "channel": catalog.channel_of(row.status, row.category),
        "title": row.title,
        "body": row.body,
        "project": row.project,
        "host": row.host,
        "url": row.url,
        "tag": row.tag,
        "actions": json.loads(row.actions_json or "[]"),
        "data": json.loads(row.data_json or "{}"),
        "read_at": row.read_at,
        "archived_at": row.archived_at,
        "producer": (
            {"id": row.producer_id, "name": json.loads(row.data_json or "{}").get("producer")}
            if row.producer_id is not None
            else None
        ),
        "source_name": row.source_name,
    }


def deliveries_of(session: Session, notification_id: int) -> list[dict]:
    rows = session.scalars(
        select(NotificationDelivery)
        .where(NotificationDelivery.notification_id == notification_id)
        .order_by(NotificationDelivery.id)
    )
    return [
        {
            "channel": d.channel,
            "target": d.target,
            "status": d.status,
            "attempts": d.attempts,
            "last_error": d.last_error,
            "sent_at": d.sent_at,
        }
        for d in rows
    ]


def unread_count(session: Session) -> int:
    return (
        session.scalar(
            select(func.count(Notification.id)).where(
                Notification.read_at.is_(None), Notification.archived_at.is_(None)
            )
        )
        or 0
    )


def mark_read(
    session: Session, ids: list[int] | None = None, all_before_id: int | None = None
) -> list[int]:
    """Marks unread rows read; returns the ids that changed."""
    query = select(Notification.id).where(Notification.read_at.is_(None))
    if ids is not None:
        query = query.where(Notification.id.in_(ids))
    elif all_before_id is not None:
        query = query.where(Notification.id <= all_before_id)
    else:
        return []
    changed = list(session.scalars(query))
    if changed:
        session.execute(
            update(Notification)
            .where(Notification.id.in_(changed))
            .values(read_at=int(time.time()))
        )
    return changed


def purge(now: int | None = None) -> int:
    now = now or int(time.time())
    cutoff = now - settings.notify_retention_d * 86400
    with session_scope() as session:
        result = session.execute(delete(Notification).where(Notification.ts < cutoff))
        # Dismiss and test pushes belong to no notification: a day is plenty.
        session.execute(
            delete(NotificationDelivery).where(
                NotificationDelivery.notification_id.is_(None),
                NotificationDelivery.created_at < now - 86400,
            )
        )
        return result.rowcount or 0


async def retention_loop() -> None:
    """Deletes old rows (deliveries cascade). Hourly check, cheap with the
    ts index; the first run happens a minute after start."""
    await asyncio.sleep(60)
    while True:
        try:
            removed = await asyncio.to_thread(purge)
            if removed:
                logger.info("notifications retention: removed %d row(s)", removed)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("notifications retention failed")
        await asyncio.sleep(RETENTION_CHECK_S)
