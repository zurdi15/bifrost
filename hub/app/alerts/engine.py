"""Rules engine (docs/notifications.md, F16): an EventBus subscriber that
turns catalogued events into inbox rows and queues their deliveries.

Rules match by topic ('*', exact, or 'prefix.*'), minimum severity and an
optional `match` object. A state topic (catalog `state=True`) speaks only
when its subject changes status: "went down" once, "back up" once, never
"still down" every time a check repeats it (notify_states remembers, across
restarts; a first sighting that is already fine says nothing). On top of
that, per-(rule, topic, variant, subject) cooldowns keep a flapping subject
from flooding — and a recovery is never muted by the cooldown of the failure
it ends. Sending is the DeliveryWorker's job, never this one's.
"""

import asyncio
import json
import logging
import time
from collections.abc import Callable

from sqlalchemy import select

from app.bus import Event, EventBus
from app.db import session_scope
from app.models import (
    AlertRule,
    Device,
    MachineToken,
    Notification,
    NotificationDelivery,
    NotifyState,
)
from app.notify import catalog, inbox
from app.notify.enrich import enrich
from app.notify.render import render

logger = logging.getLogger("bifrost.alerts")

# A producer's notification (F18): its row exists before the event does.
EXTERNAL = "notify.external"


def push_devices(session) -> list[str]:  # noqa: ANN001
    """Ids (as delivery targets) of the devices push can reach right now."""
    rows = session.execute(
        select(Device.id)
        .join(MachineToken, MachineToken.id == Device.token_id)
        .where(Device.push_state == "ok", MachineToken.revoked_at.is_(None))
        .order_by(Device.id)
    ).all()
    return [str(row[0]) for row in rows]


SEVERITY_RANK = catalog.SEVERITY_RANK
# Statuses that mean "nothing wrong": a subject first seen in one of them
# has nothing to recover from.
_FINE = frozenset({"ok", "info"})


def state_changed(topic: str, data: dict) -> bool:
    """For a state topic: record the subject's status and say whether it is
    news. Any other topic is always news."""
    spec = catalog.get(topic)
    if spec is None or not spec.state:
        return True
    tag = spec.tag(data)
    status = catalog.status_of(topic, data)
    if not tag or status is None:
        return True
    with session_scope() as session:
        row = session.get(NotifyState, tag)
        if row is not None and row.status == status:
            return False
        first = row is None
        if row is None:
            session.add(NotifyState(tag=tag, status=status, topic=topic))
        else:
            row.status, row.topic, row.since = status, topic, int(time.time())
    return not (first and status in _FINE)


def match_ok(match: dict | None, data: dict) -> bool:
    """Every key must equal the event's value; a list value means any-of."""
    if not match:
        return True
    for key, expected in match.items():
        value = data.get(key)
        if isinstance(expected, list):
            if value not in expected:
                return False
        elif value != expected:
            return False
    return True


def _legacy_subject(data: dict) -> str:
    return str(data.get("uuid") or data.get("cronjob") or data.get("name") or "")


class AlertEngine:
    def __init__(self, bus: EventBus | None = None, kick: Callable[[], None] | None = None) -> None:
        self._bus = bus
        self._kick = kick
        # None-sentinel matters: time.monotonic() is seconds since boot on
        # Linux, so a freshly booted host has small values and a 0.0
        # sentinel would read as "sent moments ago", muting every alert for
        # the first cooldown window after boot.
        self._last_sent: dict[tuple, float | None] = {}

    def matching_rules(self, topic: str, data: dict) -> list[AlertRule]:
        severity = catalog.severity(topic, data)
        with session_scope() as session:
            rules = session.scalars(
                select(AlertRule).where(AlertRule.enabled.is_(True)).order_by(AlertRule.id)
            ).all()
            matched = []
            for rule in rules:
                if not catalog.kind_matches(rule.kind, topic):
                    continue
                if SEVERITY_RANK[severity] < SEVERITY_RANK.get(rule.min_severity, 1):
                    continue
                try:
                    match = json.loads(rule.match_json) if rule.match_json else None
                except ValueError:
                    match = None
                if not match_ok(match, data):
                    continue
                matched.append(rule)
            session.expunge_all()
        return matched

    def cooled_down(self, rule: AlertRule, topic: str, data: dict) -> bool:
        spec = catalog.get(topic)
        variant = spec.variant(data) if spec else None
        subject = (spec.tag(data) if spec else None) or _legacy_subject(data)
        key = (rule.id, topic, variant, subject)
        last = self._last_sent.get(key)
        if last is not None and time.monotonic() - last < rule.cooldown_s:
            return False
        self._last_sent[key] = time.monotonic()
        return True

    def _record(self, event: Event, rules: list[AlertRule]) -> tuple[dict, int] | None:
        spec = catalog.get(event.topic)
        if spec is None:
            return None
        with session_scope() as session:
            if event.topic == EXTERNAL:
                # The producer's row is already in the inbox (POST /notify):
                # rules only decide where else it goes.
                row = session.get(Notification, event.data.get("notification_id"))
                if row is None or row.source != "producer":
                    return None
            else:
                data = enrich(session, event.topic, event.data)
                rendered = render(event.topic, data)
                if rendered is None:
                    return None
                row = inbox.create(
                    session, rendered, source="rule", data=data, ts=event.ts, event_seq=event.seq
                )
            queued: set[tuple[str, str]] = set()
            if spec.deliver:
                now = int(time.time())
                phones: list[str] | None = None
                for rule in rules:
                    if rule.notifier == "inbox":
                        continue
                    targets = [rule.target]
                    if rule.notifier == "push" and rule.target == "*":
                        # Every phone with a live subscription, each its own delivery.
                        if phones is None:
                            phones = push_devices(session)
                        targets = phones
                    for target in targets:
                        key = (rule.notifier, target)
                        if key in queued:
                            continue  # two rules, one channel+target → one delivery
                        queued.add(key)
                        session.add(
                            NotificationDelivery(
                                notification_id=row.id,
                                rule_id=rule.id,
                                channel=rule.notifier,
                                target=target,
                                status="pending",
                                next_attempt_at=now,
                                created_at=now,
                            )
                        )
            return inbox.summary_of(row), len(queued)

    async def handle(self, event: Event) -> int | None:
        """Returns the notification id when one was created."""
        spec = catalog.get(event.topic)
        if spec is None or spec.variant(event.data) is None:
            return None  # not in the catalogue, or nothing worth saying
        if event.data.get("stale"):
            return None  # persisted in the timeline, never delivered
        if not await asyncio.to_thread(state_changed, event.topic, event.data):
            return None  # the subject is still where it was: nothing new to say
        rules = await asyncio.to_thread(self.matching_rules, event.topic, event.data)
        rules = [r for r in rules if self.cooled_down(r, event.topic, event.data)]
        if not rules:
            return None
        result = await asyncio.to_thread(self._record, event, rules)
        if result is None:
            return None
        summary, queued = result
        if self._bus is not None and event.topic != EXTERNAL:
            self._bus.publish("notify.created", summary)
        if queued and self._kick is not None:
            self._kick()
        return summary["id"]


async def alerts_engine(
    bus: EventBus,
    kick: Callable[[], None] | None = None,
    queue: asyncio.Queue[Event] | None = None,
) -> None:
    """Pass a queue subscribed beforehand to see events published before
    this task first runs (the lifespan does, for hub.upgraded)."""
    engine = AlertEngine(bus, kick)
    queue = queue or bus.subscribe()
    try:
        while True:
            event = await queue.get()
            try:
                await engine.handle(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("alert handling failed for %s", event.topic)
    finally:
        bus.unsubscribe(queue)
