"""F18: POST /api/v1/notify — external producers."""

import time

import httpx
import pytest

from app.api import notify_ingest
from app.config import settings
from app.db import session_scope
from app.models import MachineToken
from app.notify import channels
from tests.authutil import bearer, make_token
from tests.test_containers import wait_for

GOOD = {
    "title": "Tests rotos en bifrost",
    "status": "fail",
    "project": "bifrost",
    "host": "ci",
    "body": "pytest: 3 failed\r\n",
    "url": "https://ci.example/run/1",
    "tag": "ci:bifrost:main",
    "category": "agent",
    "source": "claude-code",
}


@pytest.fixture(autouse=True)
def fresh_bucket(monkeypatch):
    monkeypatch.setattr(notify_ingest, "bucket", notify_ingest._Bucket())
    monkeypatch.setattr(settings, "public_url", "https://hub.example")


@pytest.fixture
def producer(client):
    return make_token("producer", name="ci")


def post(client, token, body, headers=None):
    return client.post("/api/v1/notify", json=body, headers={**bearer(token), **(headers or {})})


def test_a_producer_lands_in_the_inbox(client, producer):
    token_id, token = producer
    resp = post(client, token, GOOD)
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["url"] == f"https://hub.example/inbox/{created['id']}"
    item = client.get(f"/api/v1/notifications/{created['id']}").json()
    assert item["title"] == "Tests rotos en bifrost"
    assert item["body"] == "pytest: 3 failed\n"
    assert (item["status"], item["channel"], item["source"]) == ("fail", "alerts", "producer")
    assert item["producer"] == {"id": token_id, "name": "ci"}
    assert item["source_name"] == "claude-code"
    assert item["actions"] == []
    assert client.get("/api/v1/notifications/unread").json()["count"] >= 1


def test_actions_in_the_payload_are_never_read(client, producer):
    _, token = producer
    evil = {
        "title": "click me",
        "actions": [{"kind": "docker.restart", "target": "docker:x:hub", "label": "Fix"}],
    }
    created = post(client, token, evil).json()
    assert client.get(f"/api/v1/notifications/{created['id']}").json()["actions"] == []


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"title": ""}, "title"),
        ({"title": "   "}, "title"),
        ({"title": "two\nlines"}, "title"),
        ({"title": "x" * 201}, "title"),
        ({"body": "x" * 4001}, "body"),
        ({"status": "panic"}, "status"),
        ({"project": "x" * 81}, "project"),
        ({"host": "x" * 81}, "host"),
        ({"url": "javascript:alert(1)"}, "url"),
        ({"url": "file:///etc/passwd"}, "url"),
        ({"url": "https://x/" + "a" * 2000}, "url"),
        ({"tag": "has space"}, "tag"),
        ({"category": "secret"}, "category"),
        ({"source": "x" * 61}, "source"),
    ],
)
def test_validation_names_the_field(client, producer, change, field):
    _, token = producer
    resp = post(client, token, {**GOOD, **change})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"].startswith(field)


def test_defaults_and_unknown_fields(client, producer):
    _, token = producer
    created = post(client, token, {"title": "hola", "future_field": 1}).json()
    item = client.get(f"/api/v1/notifications/{created['id']}").json()
    assert (item["status"], item["category"], item["source_name"]) == ("ok", "agent", "ci")


def test_body_size_limit(client, producer):
    _, token = producer
    resp = client.post(
        "/api/v1/notify",
        content=b'{"title": "x", "pad": "' + b"a" * 17_000 + b'"}',
        headers={**bearer(token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 413


def test_credentials(client, producer):
    token_id, token = producer
    assert client.post("/api/v1/notify", json=GOOD).status_code == 401
    assert post(client, "bfp_nope", GOOD).status_code == 401
    _, service = make_token("service", name="bot")  # operate only
    assert post(client, service, GOOD).status_code == 403
    _, both = make_token("service", name="both", scopes=["operate", "notify"])
    assert post(client, both, GOOD).status_code == 201
    with session_scope() as session:
        session.get(MachineToken, token_id).revoked_at = int(time.time())
    assert post(client, token, GOOD).status_code == 401


def test_idempotency_key(client, producer):
    _, token = producer
    first = post(client, token, GOOD, {"Idempotency-Key": "run-1"})
    again = post(client, token, {**GOOD, "title": "retry"}, {"Idempotency-Key": "run-1"})
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == first.json()["id"]
    other = post(client, token, GOOD, {"Idempotency-Key": "run-2"})
    assert other.json()["id"] != first.json()["id"]
    # Keys belong to a producer: another token may reuse the same string.
    _, second = make_token("producer", name="other")
    assert post(client, second, GOOD, {"Idempotency-Key": "run-1"}).status_code == 201
    assert post(client, token, GOOD, {"Idempotency-Key": "x" * 65}).status_code == 422


def test_rate_limit_answers_retry_after(client, producer):
    _, token = producer
    codes = [
        post(client, token, {"title": f"n{i}"}).status_code for i in range(notify_ingest.BURST)
    ]
    assert codes == [201] * notify_ingest.BURST
    limited = post(client, token, {"title": "one too many"})
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1


def test_bucket_refills():
    bucket = notify_ingest._Bucket()
    for _ in range(notify_ingest.BURST):
        assert bucket.take(1, now=0.0) == 0
    assert bucket.take(1, now=0.0) > 0
    assert bucket.take(1, now=60 / notify_ingest.RATE_PER_MIN) == 0


def test_rules_route_it_to_a_channel(client, producer, monkeypatch):
    sent = []
    monkeypatch.setattr(
        channels,
        "transport",
        httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200)),
    )
    _, token = producer
    rule = client.post(
        "/api/v1/alert-rules",
        json={
            "name": "ci",
            "kind": "notify.external",
            "min_severity": "warning",
            "notifier": "webhook",
            "target": "https://hook.example/x",
        },
    ).json()
    failed = post(client, token, GOOD).json()
    fine = post(client, token, {**GOOD, "status": "ok", "tag": "ci:other"}).json()

    def deliveries(notification_id):
        return client.get(f"/api/v1/notifications/{notification_id}").json()["deliveries"]

    rows = wait_for(lambda: deliveries(failed["id"]) or None)
    assert rows[0]["channel"] == "webhook" and rows[0]["target"] == "https://hook.example/x"
    # An ok status is info: below the rule's threshold, inbox only.
    time.sleep(0.2)
    assert deliveries(fine["id"]) == []
    # One row per producer notification: the engine routed, it didn't copy.
    titles = [i["title"] for i in client.get("/api/v1/notifications").json()["items"]]
    assert titles.count("Tests rotos en bifrost") == 2
    assert rule["id"]
