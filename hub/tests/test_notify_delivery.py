"""DeliveryWorker: backoff, final failure event, channel payload shapes."""

import asyncio
import json
import threading
import time

import httpx
from sqlalchemy import select

from app.bus import EventBus
from app.db import session_scope
from app.models import Notification, NotificationDelivery
from app.notify import channels, delivery
from app.notify.channels import ntfy, webhook
from app.notify.delivery import DeliveryWorker


def seed(channel: str = "webhook", target: str = "https://hooks.example/x") -> tuple[int, int]:
    with session_scope() as session:
        row = Notification(
            source="test",
            topic="deploy.finished",
            status="ok",
            category="deploy",
            title="berserk 0.44.0 desplegado",
            body="Imagen x.",
            project="berserk",
            host="jotun",
            tag="deploy:berserk:0.44.0",
            url="https://hub.example/inbox/1",
        )
        session.add(row)
        session.flush()
        d = NotificationDelivery(
            notification_id=row.id,
            channel=channel,
            target=target,
            status="pending",
            next_attempt_at=0,
        )
        session.add(d)
        session.flush()
        return row.id, d.id


def delivery_row(delivery_id: int) -> NotificationDelivery:
    with session_scope() as session:
        row = session.get(NotificationDelivery, delivery_id)
        session.expunge(row)
        return row


def test_success_marks_sent(client, quiet_delivery, monkeypatch):
    sent = []
    monkeypatch.setattr(
        channels,
        "transport",
        httpx.MockTransport(lambda r: (sent.append(r), httpx.Response(200))[1]),
    )
    _, did = seed()
    assert asyncio.run(DeliveryWorker().run_once()) == 1
    row = delivery_row(did)
    assert row.status == "sent" and row.sent_at and row.attempts == 1
    assert asyncio.run(DeliveryWorker().run_once()) == 0  # nothing due any more
    assert len(sent) == 1


def test_backoff_then_failed_event(client, quiet_delivery, monkeypatch):
    monkeypatch.setattr(channels, "transport", httpx.MockTransport(lambda r: httpx.Response(503)))
    bus = EventBus()
    queue = bus.subscribe()
    worker = DeliveryWorker(bus)
    _, did = seed()
    now = int(time.time())
    expected_delays = list(delivery.BACKOFF_S)
    for attempt in range(1, delivery.MAX_ATTEMPTS + 1):
        assert asyncio.run(worker.run_once(now=10**10)) == 1
        row = delivery_row(did)
        assert row.attempts == attempt
        if attempt < delivery.MAX_ATTEMPTS:
            assert row.status == "pending"
            delay = row.next_attempt_at - now
            assert expected_delays[attempt - 1] <= delay <= expected_delays[attempt - 1] + 5
        assert "503" in (row.last_error or "")
    assert row.status == "failed"
    event = queue.get_nowait()
    assert event.topic == "notify.delivery_failed"
    assert event.data["attempts"] == delivery.MAX_ATTEMPTS
    assert event.data["title"] == "berserk 0.44.0 desplegado"


def test_claims_are_exclusive(client, quiet_delivery, monkeypatch):
    calls = []

    async def slow(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await asyncio.sleep(0.05)
        return httpx.Response(200)

    monkeypatch.setattr(channels, "transport", httpx.MockTransport(slow))
    seed()

    async def two_workers():
        return await asyncio.gather(DeliveryWorker().run_once(), DeliveryWorker().run_once())

    assert sorted(asyncio.run(two_workers())) == [0, 1]
    assert len(calls) == 1


def test_stop_waits_for_a_claim_in_flight(client, quiet_delivery, monkeypatch):
    # Cancelling the loop does not stop a claim already in its thread: stop()
    # must wait for it and hand back what it took, not leave it 'sending'.
    _, did = seed()
    started, go_on = threading.Event(), threading.Event()
    claim = DeliveryWorker._claim_due

    def held_claim(self, now):
        started.set()
        go_on.wait(5)
        return claim(self, now)

    monkeypatch.setattr(DeliveryWorker, "_claim_due", held_claim)

    async def scenario() -> None:
        worker = DeliveryWorker()
        await worker.start()
        await asyncio.to_thread(started.wait, 5)
        stopping = asyncio.create_task(worker.stop())
        await asyncio.sleep(0.1)
        assert not stopping.done()
        go_on.set()
        await stopping

    asyncio.run(scenario())
    row = delivery_row(did)
    assert (row.status, row.attempts) == ("pending", 0)


def test_release_claims_on_start(client, quiet_delivery):
    _, did = seed()
    with session_scope() as session:
        session.get(NotificationDelivery, did).status = "sending"
    DeliveryWorker()._release_claims()
    assert delivery_row(did).status == "pending"


VIEW = {
    "id": 1,
    "ts": 1766234567,
    "topic": "deploy.finished",
    "status": "ok",
    "severity": "info",
    "category": "deploy",
    "channel": "deploys",
    "title": "berserk 0.44.0 desplegado",
    "body": "Imagen x.",
    "project": "berserk",
    "host": "jotun",
    "url": "https://hub.example/inbox/1",
    "tag": "deploy:berserk:0.44.0",
    "data": {"app": "berserk"},
}


def test_ntfy_payload():
    assert ntfy.split_topic_url("https://ntfy.example/sub/topic") == (
        "https://ntfy.example/sub",
        "topic",
    )
    payload = ntfy.payload_of("topic", VIEW)
    assert payload["title"] == VIEW["title"] and payload["message"] == "Imagen x."
    assert payload["priority"] == 3 and payload["click"] == VIEW["url"]
    assert ntfy.payload_of("t", {**VIEW, "channel": "alerts", "status": "fail"})["priority"] == 4


def test_webhook_payload():
    payload = webhook.payload_of(VIEW)
    assert set(payload) == {
        "topic", "severity", "status", "category", "ts", "title", "body",
        "project", "host", "url", "tag", "data",
    }  # fmt: skip
    assert json.dumps(payload)


def test_engine_kick_wakes_the_worker(client, monkeypatch):
    """End to end through the running app: a rule on the bus → a request."""
    sent = []
    monkeypatch.setattr(
        channels,
        "transport",
        httpx.MockTransport(lambda r: (sent.append(r), httpx.Response(200))[1]),
    )
    client.post(
        "/api/v1/alert-rules",
        json={"name": "w", "kind": "*", "notifier": "webhook", "target": "https://hooks.example/k"},
    )
    client.portal.call(
        lambda: client.app.state.bus.publish("node.status", {"uuid": "u", "status": "offline"})
    )
    deadline = time.time() + 5
    while not sent and time.time() < deadline:
        time.sleep(0.02)
    assert len(sent) == 1
    with session_scope() as session:
        assert session.scalars(select(NotificationDelivery.status)).all() == ["sent"]
