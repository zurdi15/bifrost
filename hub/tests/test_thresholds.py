"""Metric thresholds (F21): readings from the bus, for_s, hysteresis, the
API, and the defaults that replace a deployment bot's checks."""

from app.alerts.thresholds import Rule, ThresholdWatcher, fmt, load_rules, readings_of
from app.bus import Event, EventBus
from app.notify.render import render
from tests.authutil import CSRF, make_session, oidc  # noqa: F401

UUID = "6f1c2a9e-0000-4000-8000-000000000001"


def rule(**kw) -> Rule:
    base = {
        "id": 1,
        "name": "Disco casi lleno",
        "metric": "fs.used_pct",
        "node": "*",
        "subject": "*",
        "op": ">",
        "value": 90.0,
        "for_s": 300,
        "severity": "warn",
    }
    return Rule(**{**base, **kw})


def fs(pct: float, ts: int, mount: str = "/mnt/nas", stale: bool = False) -> Event:
    mounts = [{"mountpoint": mount, "used_pct": pct, "stale": stale}]
    return Event("fs.updated", {"uuid": UUID, "mounts": mounts}, ts=ts)


def watcher(*rules: Rule) -> tuple[ThresholdWatcher, list[Event]]:
    bus = EventBus()
    queue = bus.subscribe()
    w = ThresholdWatcher(bus)
    w.set_rules(list(rules))
    events: list[Event] = []

    def drain() -> list[Event]:
        while not queue.empty():
            events.append(queue.get_nowait())
        return events

    w.drain = drain  # type: ignore[attr-defined]
    return w, events


def test_readings_from_each_source():
    live = Event(
        "metrics.live",
        {"uuid": UUID, "samples": {"mem.pct": 81.5, "cpu.load5": 6.0, "cpu.cores": 4}},
    )
    assert {(r.metric, r.value) for r in readings_of(live)} == {
        ("mem.used_pct", 81.5),
        ("load5_per_core", 1.5),
    }
    no_cores = Event("metrics.live", {"uuid": UUID, "samples": {"cpu.load5": 6.0}})
    assert readings_of(no_cores) == []  # an old agent: no per-core load, no guess
    assert [r.subject for r in readings_of(fs(50, 0))] == ["/mnt/nas"]
    assert readings_of(fs(99, 0, stale=True)) == []  # a stale mount reports old numbers
    disks = Event("disk.updated", {"uuid": UUID, "disks": [{"serial": "S1", "temp_c": 51}]})
    assert [(r.metric, r.subject, r.value) for r in readings_of(disks)] == [
        ("disk.temp_c", "S1", 51.0)
    ]


def test_breach_needs_for_s_then_hysteresis_before_recovering():
    w, _ = watcher(rule())
    w.handle(fs(95, 1000))
    w.handle(fs(96, 1200))
    assert w.drain() == []  # 200 s past the line: not yet
    w.handle(fs(96, 1300))
    [breach] = w.drain()
    assert breach.topic == "metric.threshold.breached"
    assert breach.data["reading"] == "96%" and breach.data["limit"] == "90%"
    assert breach.data["duration_s"] == 300 and breach.data["subject"] == "/mnt/nas"
    w.handle(fs(97, 1400))
    w.handle(fs(88, 1500))  # under the line but inside the 5 % band
    assert len(w.drain()) == 1
    w.handle(fs(85, 1600))
    assert [e.topic for e in w.drain()][-1] == "metric.threshold.recovered"


def test_a_dip_restarts_the_clock():
    w, _ = watcher(rule())
    w.handle(fs(95, 1000))
    w.handle(fs(80, 1200))
    w.handle(fs(95, 1250))
    w.handle(fs(95, 1500))
    assert w.drain() == []
    w.handle(fs(95, 1550))
    assert len(w.drain()) == 1


def test_scope_by_node_and_subject_and_below_rules():
    w, _ = watcher(
        rule(id=1, node="other-node", for_s=0),
        rule(id=2, subject="/", for_s=0),
        rule(id=3, metric="disk.temp_c", op="<", value=5, for_s=0, name="Disco frío"),
    )
    w.handle(fs(99, 1, mount="/mnt/nas"))
    assert w.drain() == []
    w.handle(fs(99, 1, mount="/"))
    assert [e.data["threshold_id"] for e in w.drain()] == [2]
    cold = Event("disk.updated", {"uuid": UUID, "disks": [{"serial": "S1", "temp_c": 3}]}, ts=2)
    w.handle(cold)
    assert w.drain()[-1].data["threshold_id"] == 3


def test_an_edited_rule_starts_over():
    w, _ = watcher(rule(for_s=0))
    w.handle(fs(95, 1))
    assert len(w.drain()) == 1
    w.set_rules([rule(for_s=0)])  # unchanged: still breached, no second alert
    w.handle(fs(95, 2))
    assert len(w.drain()) == 1
    w.set_rules([rule(for_s=0, value=92)])  # edited: evaluated afresh
    w.handle(fs(95, 3))
    assert len(w.drain()) == 2


def test_formatting():
    assert fmt("fs.used_pct", 93.0) == "93%"
    assert fmt("fs.used_pct", 93.44) == "93.4%"
    assert fmt("load5_per_core", 1.5) == "1.50"
    assert fmt("disk.temp_c", 51) == "51 °C"


def test_messages_render():
    w, _ = watcher(rule(for_s=0))
    w.handle(fs(95, 1))
    [breach] = w.drain()
    data = {**breach.data, "node_name": "jotun"}
    rendered = render(breach.topic, data, "es")
    assert rendered.title == "Disco casi lleno en jotun"
    assert rendered.body == "/mnt/nas: 95%, pasado el límite de 90%."
    assert rendered.status == "warn" and rendered.channel == "alerts"


def test_defaults_replace_the_bot(client):
    defaults = {(r.metric, r.op, r.value) for r in load_rules()}
    assert defaults == {("fs.used_pct", ">", 90.0), ("load5_per_core", ">", 1.0)}


def test_api_crud_and_auth(client, oidc):  # noqa: F811
    body = {"name": "Memoria", "metric": "mem.used_pct", "value": 95, "for_s": 120}
    assert client.post("/api/v1/thresholds", json=body).status_code == 401
    client.cookies.set("bf_session", make_session())
    assert client.post("/api/v1/thresholds", json=body).status_code == 403  # no CSRF header
    created = client.post("/api/v1/thresholds", json=body, headers=CSRF).json()
    assert created["node"] == "*" and created["op"] == ">" and created["severity"] == "warn"
    bad = {**body, "metric": "cpu.pct"}
    assert client.post("/api/v1/thresholds", json=bad, headers=CSRF).status_code == 422
    path = f"/api/v1/thresholds/{created['id']}"
    patched = client.patch(path, json={"enabled": False}, headers=CSRF).json()
    assert patched["enabled"] is False
    assert client.patch(path, json={"value": None}, headers=CSRF).status_code == 422
    assert len(client.get("/api/v1/thresholds").json()) == 3
    assert client.delete(path, headers=CSRF).status_code == 204
    assert client.delete(path, headers=CSRF).status_code == 404
