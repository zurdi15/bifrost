"""Alert rules API and the rules engine → inbox rows + outbox deliveries."""

import asyncio
import json
import time

import httpx
from sqlalchemy import select

from app.alerts import engine as alerts
from app.bus import Event
from app.db import session_scope
from app.models import Notification, NotificationDelivery
from app.notify import channels
from app.notify.delivery import DeliveryWorker
from tests.conftest import agent_headers, hello_frame  # noqa: F401


def make_event(topic: str, data: dict) -> Event:
    return Event(topic=topic, data=data, seq=1, ts=int(time.time()))


def capture(monkeypatch, status: int = 200) -> list[httpx.Request]:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(status)

    monkeypatch.setattr(channels, "transport", httpx.MockTransport(handler))
    return sent


def drain() -> None:
    asyncio.run(DeliveryWorker().run_once())


def rule(client, **body) -> dict:
    response = client.post("/api/v1/alert-rules", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_seeded_inbox_rules(client):
    rules = client.get("/api/v1/alert-rules").json()
    seeded = {(r["kind"], r["min_severity"]) for r in rules if r["notifier"] == "inbox"}
    assert seeded == {("*", "warning"), ("deploy.*", "info"), ("hub.upgraded", "info")}


def test_rule_crud_and_validation(client):
    created = rule(
        client,
        name="down alerts",
        kind="node.status",
        notifier="ntfy",
        target="https://ntfy.sh/bifrost-test",
    )
    assert created["min_severity"] == "warning"
    assert created["match"] is None

    def status_of(body: dict) -> int:
        return client.post("/api/v1/alert-rules", json=body).status_code

    assert status_of({"name": "x", "kind": "nope", "notifier": "ntfy", "target": "t"}) == 422
    assert status_of({"name": "x", "notifier": "carrier-pigeon", "target": "t"}) == 422
    assert status_of({"name": "x", "notifier": "webhook"}) == 422  # needs a target
    assert status_of({"name": "x", "kind": "deploy.*", "notifier": "inbox"}) == 201
    assert status_of({"name": "x", "kind": "nothing.*", "notifier": "inbox"}) == 422
    assert status_of({"name": "x", "notifier": "inbox", "match": {"a": {"b": 1}}}) == 422

    patched = client.patch(
        f"/api/v1/alert-rules/{created['id']}",
        json={"enabled": False, "match": {"status": ["offline", "degraded"]}},
    ).json()
    assert patched["enabled"] is False
    assert patched["match"] == {"status": ["offline", "degraded"]}
    cleared = client.patch(f"/api/v1/alert-rules/{created['id']}", json={"match": {}}).json()
    assert cleared["match"] is None
    assert client.delete(f"/api/v1/alert-rules/{created['id']}").status_code == 204


def test_alert_kinds(client):
    kinds = {k["topic"]: k for k in client.get("/api/v1/alert-kinds").json()}
    assert kinds["deploy.failed"]["severity_hint"] == "warning"
    assert kinds["deploy.finished"]["severity_hint"] == "info"
    assert kinds["node.status"]["label"]
    assert "metrics.live" not in kinds and "containers.updated" not in kinds


def test_engine_records_once_and_queues_deliveries(client, quiet_delivery, monkeypatch):
    sent = capture(monkeypatch)
    rule(
        client,
        name="downs",
        kind="node.status",
        notifier="ntfy",
        target="https://ntfy.sh/topic",
        cooldown_s=60,
    )
    rule(
        client,
        name="everything",
        kind="*",
        min_severity="info",
        notifier="webhook",
        target="https://hooks.example/x",
    )
    rule(  # same channel+target as the first: one delivery, not two
        client, name="dup", kind="*", notifier="ntfy", target="https://ntfy.sh/topic"
    )
    engine = alerts.AlertEngine()

    async def scenario():
        first = await engine.handle(
            make_event("node.status", {"uuid": "abc123", "status": "offline", "name": "asgard"})
        )
        assert first is not None
        # Cooldown suppresses an immediate repeat for the same subject.
        assert (
            await engine.handle(
                make_event("node.status", {"uuid": "abc123", "status": "offline", "name": "x"})
            )
            is None
        )
        # A different subject is not affected.
        assert (
            await engine.handle(make_event("node.status", {"uuid": "otro", "status": "offline"}))
            is not None
        )
        return first

    first = asyncio.run(scenario())
    with session_scope() as session:
        row = session.get(Notification, first)
        assert row.title == "asgard offline" and row.status == "fail" and row.source == "rule"
        deliveries = session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.notification_id == first)
        ).all()
        assert sorted(d.channel for d in deliveries) == ["ntfy", "webhook"]

    drain()
    assert len(sent) == 4
    ntfy = next(r for r in sent if "ntfy.sh" in str(r.url))
    assert str(ntfy.url) == "https://ntfy.sh/"
    payload = json.loads(ntfy.content)
    assert payload["topic"] == "topic" and payload["priority"] == 4
    webhook = json.loads(next(r for r in sent if "hooks.example" in str(r.url)).content)
    assert webhook["severity"] == "warning" and webhook["status"] == "fail"
    assert webhook["tag"].startswith("node:")


def test_recovery_is_not_muted_by_the_failure_cooldown(client, monkeypatch):
    capture(monkeypatch)
    rule(
        client,
        name="all",
        kind="node.status",
        min_severity="info",
        notifier="webhook",
        target="https://hooks.example/n",
        cooldown_s=3600,
    )
    engine = alerts.AlertEngine()

    async def scenario():
        down = await engine.handle(make_event("node.status", {"uuid": "n1", "status": "offline"}))
        up = await engine.handle(make_event("node.status", {"uuid": "n1", "status": "online"}))
        return down, up

    down, up = asyncio.run(scenario())
    assert down is not None and up is not None


def test_engine_severity_filter_and_match(client, quiet_delivery, monkeypatch):
    sent = capture(monkeypatch)
    rule(client, name="warnings", kind="*", notifier="webhook", target="https://hooks.example/w")
    rule(
        client,
        name="only backup",
        kind="k8s.cronjob.run",
        min_severity="info",
        notifier="webhook",
        target="https://hooks.example/b",
        match={"cronjob": "backup"},
    )
    engine = alerts.AlertEngine()

    async def scenario():
        # info event, no info rule for it (nor the seeded inbox ones).
        assert (
            await engine.handle(make_event("node.status", {"uuid": "n", "status": "online"}))
            is None
        )
        await engine.handle(
            make_event(
                "k8s.cronjob.run",
                {"cronjob": "backup", "namespace": "b", "succeeded": False, "failure_reason": "x"},
            )
        )
        await engine.handle(
            make_event("k8s.cronjob.run", {"cronjob": "other", "namespace": "b", "succeeded": True})
        )

    asyncio.run(scenario())
    drain()
    urls = sorted(str(r.url) for r in sent)
    assert urls == ["https://hooks.example/b", "https://hooks.example/w"]


def test_uncatalogued_and_quiet_events_create_nothing(client, monkeypatch):
    capture(monkeypatch)
    rule(
        client, name="all", kind="*", min_severity="info", notifier="webhook", target="https://h/x"
    )
    engine = alerts.AlertEngine()

    async def scenario():
        assert await engine.handle(make_event("containers.updated", {"uuid": "n"})) is None
        assert await engine.handle(make_event("metrics.live", {"uuid": "n"})) is None
        assert await engine.handle(make_event("notify.created", {"id": 1})) is None
        healthy = {"uuid": "n", "disks": [{"serial": "a", "smart_status": "passed"}]}
        assert await engine.handle(make_event("disk.updated", healthy)) is None
        stale = {"source": "k8s", "app": "a", "to_revision": "abc", "stale": True, "images": []}
        assert await engine.handle(make_event("deploy.synced", stale)) is None

    asyncio.run(scenario())
    with session_scope() as session:
        assert session.scalars(select(Notification)).all() == []


def test_inbox_only_topics_never_deliver(client, monkeypatch):
    capture(monkeypatch)
    rule(client, name="w", kind="*", notifier="webhook", target="https://hooks.example/w")
    engine = alerts.AlertEngine()
    nid = asyncio.run(
        engine.handle(
            make_event(
                "notify.delivery_failed",
                {"channel": "ntfy", "target": "1", "attempts": 6, "error": "x", "title": "t"},
            )
        )
    )
    assert nid is not None  # the seeded inbox rule records it
    with session_scope() as session:
        assert session.scalars(select(NotificationDelivery)).all() == []


def test_cooldown_on_freshly_booted_host(client, monkeypatch):
    """Regression: time.monotonic() is seconds since boot on Linux. Right
    after boot its value is smaller than the cooldown window, and a 0.0
    'never sent' sentinel made the engine mute every alert until uptime
    exceeded cooldown_s. Caught by CI runners, which always boot fresh."""
    capture(monkeypatch)
    monkeypatch.setattr(alerts.time, "monotonic", lambda: 40.0)
    rule(
        client,
        name="boot",
        kind="node.status",
        notifier="webhook",
        target="https://hooks.example/boot",
        cooldown_s=300,
    )
    engine = alerts.AlertEngine()
    nid = asyncio.run(engine.handle(make_event("node.status", {"uuid": "n1", "status": "offline"})))
    assert nid is not None  # first-ever alert must never be suppressed


def test_rule_test_endpoint(client, monkeypatch):
    capture(monkeypatch)
    created = rule(client, name="t", notifier="webhook", target="https://hooks.example/t")
    assert client.post(f"/api/v1/alert-rules/{created['id']}/test").json() == {"sent": True}

    capture(monkeypatch, status=500)
    assert client.post(f"/api/v1/alert-rules/{created['id']}/test").status_code == 502

    inbox_rule = rule(client, name="i", notifier="inbox")
    assert client.post(f"/api/v1/alert-rules/{inbox_rule['id']}/test").json() == {"sent": False}


def test_telegram_is_no_longer_a_notifier(client):
    response = client.post(
        "/api/v1/alert-rules",
        json={"name": "tg", "kind": "*", "notifier": "telegram", "target": "-100555"},
    )
    assert response.status_code == 422


def test_unknown_notifier_rejected(client):
    response = client.post(
        "/api/v1/alert-rules",
        json={"name": "bad", "kind": "*", "notifier": "smoke", "target": "x"},
    )
    assert response.status_code == 422


def _offline(uuid: str = "n1") -> Event:
    return make_event("node.status", {"uuid": uuid, "status": "offline", "name": "asgard"})


def _online(uuid: str = "n1") -> Event:
    return make_event("node.status", {"uuid": uuid, "status": "online", "name": "asgard"})


def test_a_state_notifies_when_it_changes_not_while_it_lasts(client, monkeypatch):
    capture(monkeypatch)
    rule(
        client,
        name="w",
        kind="*",
        min_severity="info",
        notifier="webhook",
        target="https://h.example/w",
        cooldown_s=0,
    )
    engine = alerts.AlertEngine()
    assert asyncio.run(engine.handle(_offline())) is not None
    # The same condition repeated (a check every 30 s) is not news.
    assert asyncio.run(engine.handle(_offline())) is None
    # Another topic about the same subject in the same status neither.
    down = make_event("endpoint.status", {"uuid": "n1", "ok": False})
    assert asyncio.run(engine.handle(down)) is None
    assert asyncio.run(engine.handle(_online())) is not None  # recovery: once
    assert asyncio.run(engine.handle(_online())) is None
    assert asyncio.run(engine.handle(_offline())) is not None  # down again: news
    # A fresh engine (a hub restart) remembers where every subject was.
    assert asyncio.run(alerts.AlertEngine().handle(_offline())) is None


def test_a_subject_first_seen_fine_says_nothing(client):
    engine = alerts.AlertEngine()
    assert asyncio.run(engine.handle(_online("fresh"))) is None
    assert asyncio.run(engine.handle(_offline("fresh"))) is not None


def _clone(variant: str, working_dir: str = "/srv/ginnugagap") -> Event:
    return make_event(
        f"gitops.clone.{variant}",
        {"uuid": "n1", "working_dir": working_dir, "project": "ginnugagap"},
    )


def test_a_clone_notifies_when_its_state_changes(client, monkeypatch):
    """2026-12-21: «clone behind» arrived twice in minutes, once on a push and
    once after a hub restart, for the same clone that had not moved."""
    capture(monkeypatch)
    rule(
        client,
        name="w",
        kind="*",
        min_severity="info",
        notifier="webhook",
        target="https://h.example/w",
        cooldown_s=0,
    )
    engine = alerts.AlertEngine()
    # A new clone that is fine says nothing.
    assert asyncio.run(engine.handle(_clone("clean"))) is None
    assert asyncio.run(engine.handle(_clone("behind"))) is not None
    assert asyncio.run(engine.handle(_clone("behind"))) is None
    # dirty and behind share the subject: same severity, not news either.
    assert asyncio.run(engine.handle(_clone("dirty"))) is None
    assert asyncio.run(alerts.AlertEngine().handle(_clone("behind"))) is None
    assert asyncio.run(engine.handle(_clone("clean"))) is not None  # back in step: once
    # Another clone on the same node is another subject.
    assert asyncio.run(engine.handle(_clone("behind", "/srv/other"))) is not None


def test_occurrences_are_not_states(client):
    rule(
        client,
        name="w",
        kind="container.event",
        min_severity="info",
        notifier="webhook",
        target="https://h.example/w",
        cooldown_s=0,
    )
    engine = alerts.AlertEngine()
    # Same container dying twice: two occurrences, both worth saying.
    died = make_event(
        "container.event", {"uuid": "n1", "name": "romm", "action": "die", "image": "romm:1"}
    )
    assert asyncio.run(engine.handle(died)) is not None
    assert asyncio.run(engine.handle(died)) is not None
