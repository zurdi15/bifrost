"""The push channel (F19) with webpush() stubbed: headers per channel, the
Topic, the size cut, dead subscriptions and retries through the worker."""

import asyncio
import json

import pytest
from pywebpush import WebPushException

from app.bus import EventBus
from app.db import session_scope
from app.models import Device, NotificationDelivery
from app.notify.channels import webpush
from app.notify.delivery import DeliveryWorker
from tests.test_notify_delivery import delivery_row, seed
from tests.test_webpush_crypto import Phone, register


class Stub:
    def __init__(self, statuses: list[int] | None = None) -> None:
        self.statuses = list(statuses or [])
        self.calls: list[dict] = []

    def __call__(self, subscription, data, ttl, headers):  # noqa: ANN001
        self.calls.append({"sub": subscription, "data": json.loads(data), "ttl": ttl, **headers})
        if self.statuses:
            status = self.statuses.pop(0)
            if status >= 300:

                class Response:
                    status_code = status

                raise WebPushException("push failed", response=Response())


@pytest.fixture
def stub(monkeypatch):
    s = Stub()
    monkeypatch.setattr(webpush, "_post", s)
    return s


def view(channel: str = "alerts", **extra) -> dict:
    return {
        "id": 7,
        "ts": 1,
        "topic": "node.status",
        "status": "down",
        "category": "infra",
        "channel": channel,
        "title": "jotun caído",
        "body": "Sin latido.",
        "tag": "node:jotun",
        **extra,
    }


@pytest.mark.parametrize(
    ("channel", "ttl", "urgency"),
    [("alerts", 86400, "high"), ("deploys", 43200, "normal"), ("info", 3600, "low")],
)
def test_headers_per_channel(client, stub, channel, ttl, urgency):
    device = register(Phone())
    asyncio.run(webpush.send(str(device), view(channel)))
    [call] = stub.calls
    assert call["ttl"] == ttl and call["Urgency"] == urgency
    assert call["Topic"] == webpush.topic_of("node:jotun") and len(call["Topic"]) == 32


def test_dismiss_and_test_payloads(client, stub):
    device = register(Phone())
    asyncio.run(webpush.send(str(device), {"dismiss": [4, 5]}))
    asyncio.run(webpush.send(str(device), {"test": {"title": "T", "body": "B"}}))
    dismiss, test = stub.calls
    assert dismiss["data"] == {"v": 1, "type": "dismiss", "ids": [4, 5]}
    assert dismiss["ttl"] == 600 and dismiss["Urgency"] == "low" and "Topic" not in dismiss
    assert test["data"] == {"v": 1, "type": "test", "id": 0, "title": "T", "body": "B"}
    assert test["ttl"] == 60


def test_size_cut():
    payload = webpush.payload_of(view(body="é" * 5000, title="t" * 300))
    size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
    assert size <= webpush.MAX_PAYLOAD
    assert payload["truncated"] is True and payload["body"].endswith("…")
    assert payload["title"] == "t" * 300  # the body went first and was enough
    small = webpush.payload_of(view())
    assert small["truncated"] is False and small["body"] == "Sin latido."


def test_dead_subscription_marks_the_device_gone_and_says_so(client, quiet_delivery, stub):
    stub.statuses = [410]
    device = register(Phone())
    _, did = seed(channel="push", target=str(device))
    bus = EventBus()
    queue = bus.subscribe()
    asyncio.run(DeliveryWorker(bus).run_once())
    assert delivery_row(did).status == "gone"
    with session_scope() as session:
        assert session.get(Device, device).push_state == "gone"
    event = queue.get_nowait()
    assert event.topic == "device.push_gone"
    assert event.data == {"device_id": device, "device": "Pixel 8", "owner": "alice"}
    # Nothing more is ever tried for it.
    stub.calls.clear()
    _, again = seed(channel="push", target=str(device))
    asyncio.run(DeliveryWorker(bus).run_once())
    assert delivery_row(again).status == "gone" and stub.calls == []


def test_413_shrinks_and_retries_once(client, quiet_delivery, stub):
    stub.statuses = [413, 201]
    device = register(Phone())
    _, did = seed(channel="push", target=str(device))
    asyncio.run(DeliveryWorker().run_once())
    assert delivery_row(did).status == "sent" and len(stub.calls) == 2


def test_other_failures_retry_with_backoff(client, quiet_delivery, stub):
    stub.statuses = [503]
    device = register(Phone())
    _, did = seed(channel="push", target=str(device))
    asyncio.run(DeliveryWorker().run_once())
    row = delivery_row(did)
    assert row.status == "pending" and row.attempts == 1
    assert "push.example" in row.last_error and "/up/abc" not in row.last_error


def test_dismiss_gives_up_after_one_retry(client, quiet_delivery, stub):
    stub.statuses = [503, 503]
    device = register(Phone())
    with session_scope() as session:
        row = NotificationDelivery(
            notification_id=None,
            kind="dismiss",
            payload_json=json.dumps({"ids": [1]}),
            channel="push",
            target=str(device),
            status="pending",
            next_attempt_at=0,
        )
        session.add(row)
        session.flush()
        did = row.id
    bus = EventBus()
    queue = bus.subscribe()
    worker = DeliveryWorker(bus)
    asyncio.run(worker.run_once())
    with session_scope() as session:
        session.get(NotificationDelivery, did).next_attempt_at = 0
    asyncio.run(worker.run_once())
    assert delivery_row(did).status == "failed"
    assert queue.empty()  # no "delivery failed" notification for a dismiss
