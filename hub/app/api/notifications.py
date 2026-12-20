"""Inbox API (docs/notifications.md, F16). Reads are open like the rest of
the dashboard; read/archived marks change nothing but presentation."""

import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Notification
from app.notify import catalog, inbox

router = APIRouter()

LIMIT_MAX = 200


def _csv(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


@router.get("/notifications")
def list_notifications(
    limit: int = Query(50, ge=1, le=LIMIT_MAX),
    before_id: int | None = None,
    status: str | None = None,
    category: str | None = None,
    channel: str | None = None,
    unread: bool | None = None,
    tag: str | None = None,
    archived: bool = False,
    session: Session = Depends(get_session),
) -> dict:
    query = select(Notification).order_by(Notification.id.desc()).limit(limit + 1)
    if before_id is not None:
        query = query.where(Notification.id < before_id)
    if statuses := _csv(status):
        query = query.where(Notification.status.in_(statuses))
    if categories := _csv(category):
        query = query.where(Notification.category.in_(categories))
    if channels := _csv(channel):
        # Derived, not stored: alerts = status in fail/warn/ask; the rest by
        # category among the non-alert statuses.
        alerts = Notification.status.in_(catalog.ALERT_STATUSES)
        calm = Notification.status.not_in(catalog.ALERT_STATUSES)
        clauses = []
        if "alerts" in channels:
            clauses.append(alerts)
        if "deploys" in channels:
            clauses.append(calm & (Notification.category == "deploy"))
        if "agents" in channels:
            clauses.append(calm & (Notification.category == "agent"))
        if "info" in channels:
            clauses.append(calm & Notification.category.in_(("system", "action")))
        if clauses:
            query = query.where(or_(*clauses))
    if unread is True:
        query = query.where(Notification.read_at.is_(None))
    elif unread is False:
        query = query.where(Notification.read_at.is_not(None))
    if tag:
        query = query.where(Notification.tag == tag)
    query = query.where(
        Notification.archived_at.is_not(None) if archived else Notification.archived_at.is_(None)
    )
    rows = list(session.scalars(query))
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [inbox.view_of(r) for r in rows],
        "next_before_id": rows[-1].id if more and rows else None,
    }


@router.get("/notifications/unread")
def unread(session: Session = Depends(get_session)) -> dict:
    return {"count": inbox.unread_count(session)}


@router.get("/notifications/{notification_id}")
def get_notification(notification_id: int, session: Session = Depends(get_session)) -> dict:
    row = session.get(Notification, notification_id)
    if row is None:
        raise HTTPException(status_code=404, detail="notification not found")
    return {**inbox.view_of(row), "deliveries": inbox.deliveries_of(session, row.id)}


class ReadBody(BaseModel):
    ids: list[int] | None = None
    all_before_id: int | None = None


@router.post("/notifications/read")
def mark_read(body: ReadBody, request: Request, session: Session = Depends(get_session)) -> dict:
    if body.ids is None and body.all_before_id is None:
        raise HTTPException(status_code=422, detail="give ids or all_before_id")
    changed = inbox.mark_read(session, ids=body.ids, all_before_id=body.all_before_id)
    session.commit()
    if changed:
        request.app.state.bus.publish("notify.read", {"ids": changed})
    return {"updated": len(changed)}


def _set_archived(session: Session, notification_id: int, archived: bool) -> None:
    row = session.get(Notification, notification_id)
    if row is None:
        raise HTTPException(status_code=404, detail="notification not found")
    row.archived_at = int(time.time()) if archived else None


@router.post("/notifications/{notification_id}/archive", status_code=204)
def archive(notification_id: int, session: Session = Depends(get_session)) -> Response:
    _set_archived(session, notification_id, True)
    return Response(status_code=204)


@router.post("/notifications/{notification_id}/unarchive", status_code=204)
def unarchive(notification_id: int, session: Session = Depends(get_session)) -> Response:
    _set_archived(session, notification_id, False)
    return Response(status_code=204)
