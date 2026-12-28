"""The event timeline is kept for a while, not for ever."""

import asyncio
import time

import pytest
from sqlalchemy import select

from app import events
from app.config import settings
from app.db import session_scope
from app.models import DbEvent

DAY = 86400


@pytest.fixture
def timeline(client, monkeypatch):
    """Seven expired events and two that are not, one just inside the limit."""
    monkeypatch.setattr(events, "PURGE_BATCH", 3)
    monkeypatch.setattr(events, "PURGE_PAUSE_S", 0)
    now = int(time.time())
    with session_scope() as session:
        for age in [*range(91, 98), 89, 0]:
            session.add(DbEvent(ts=now - age * DAY, kind="retention.test", subject=str(age)))


def ages() -> list[str]:
    stmt = select(DbEvent.subject).where(DbEvent.kind == "retention.test").order_by(DbEvent.ts)
    with session_scope() as session:
        return list(session.scalars(stmt))


def test_expired_events_go_in_batches(timeline):
    # The oldest first, and never more than a batch per transaction.
    assert events.purge_batch() == 3
    assert ages() == ["94", "93", "92", "91", "89", "0"]
    assert asyncio.run(events.purge()) == 4
    assert ages() == ["89", "0"]
    assert asyncio.run(events.purge()) == 0


def test_zero_keeps_everything(timeline, monkeypatch):
    monkeypatch.setattr(settings, "events_retention_d", 0)
    assert asyncio.run(events.purge()) == 0
    assert len(ages()) == 9


def test_the_hub_runs_it(client):
    async def names() -> set[str]:
        return {task.get_name() for task in asyncio.all_tasks()}

    assert "events-retention" in client.portal.call(names)
