import asyncio

import httpx

from app.bus import EventBus
from app.checks import services


def route(host: str, port: int, container: str) -> dict:
    return {
        "host": host,
        "node": "n",
        "port": port,
        "container": container,
        "source": "derived",
        "hide": False,
    }


ROUTE_OK = route("ok.lab", 1, "a")
ROUTE_DOWN = route("down.lab", 2, "b")


def test_sweep_records_and_publishes_transitions(client, monkeypatch):
    monkeypatch.setattr("app.api.gateway._diagnose", lambda s, d: ([ROUTE_OK, ROUTE_DOWN], []))
    behavior = {"down.lab": 502}

    def responder(request: httpx.Request) -> httpx.Response:
        return httpx.Response(behavior.get(request.url.host, 200))

    monkeypatch.setattr(services, "transport", httpx.MockTransport(responder))
    services.reset()
    bus = EventBus()
    queue = bus.subscribe()

    asyncio.run(services.sweep_once(bus))
    assert services.results["ok.lab"]["ok"] is True
    assert services.results["ok.lab"]["status"] == 200
    assert services.results["down.lab"]["ok"] is False
    # First sight is baseline, not a transition — silence.
    assert queue.qsize() == 0

    # The broken one recovers → exactly one transition event.
    behavior.pop("down.lab")
    asyncio.run(services.sweep_once(bus))
    assert queue.qsize() == 1
    event = queue.get_nowait()
    assert event.topic == "endpoint.status"
    assert event.data == {"host": "down.lab", "ok": True, "status": 200, "kind": "service"}

    # The report carries the latest result per route.
    report = client.get("/api/v1/gateway/report").json()
    checks = {r["host"]: r["check"] for r in report["routes"]}
    assert checks["down.lab"]["ok"] is True

    services.reset()


def test_gateway_404_is_down_but_auth_walls_are_up():
    """A routed host answering 404 at its root is the gateway's "no vhost
    matched" page, not the service — that must read as DOWN. 401/403 are the
    service itself asking for credentials."""
    assert services._reachable(200) is True
    assert services._reachable(302) is True
    assert services._reachable(401) is True
    assert services._reachable(403) is True
    assert services._reachable(404) is False
    assert services._reachable(502) is False


def test_sweep_keeps_a_history_per_host(client, monkeypatch):
    monkeypatch.setattr("app.api.gateway._diagnose", lambda s, d: ([ROUTE_OK, ROUTE_DOWN], []))
    monkeypatch.setattr(
        services,
        "transport",
        httpx.MockTransport(
            lambda request: httpx.Response(502 if request.url.host == "down.lab" else 200)
        ),
    )
    services.reset()
    metrics = client.app.state.metrics

    async def sweep():
        await services.sweep_once(EventBus(), metrics)
        await metrics.flush_now()

    client.portal.call(sweep)

    history = client.get("/api/v1/gateway/history", params={"host": "ok.lab"}).json()
    assert history["res"] == "1m"  # a day by default: aggregated rows
    raw = client.get("/api/v1/gateway/history", params={"host": "ok.lab", "res": "raw"}).json()
    assert [row[1] for row in raw["series"]["up"]] == [1.0]
    assert len(raw["series"]["latency_ms"]) == 1

    # Down: the failure is recorded, and no made-up latency with it.
    down = client.get("/api/v1/gateway/history", params={"host": "down.lab", "res": "raw"}).json()
    assert [row[1] for row in down["series"]["up"]] == [0.0]
    assert down["series"]["latency_ms"] == []

    unknown = client.get("/api/v1/gateway/history", params={"host": "nope.lab"}).json()
    assert unknown["series"] == {"latency_ms": [], "up": []}

    services.reset()


# ── the clusters' Ingresses ──────────────────────────────────────────────────


def target(host: str, **state) -> services.ClusterHost:
    return services.ClusterHost(host, f"https://{host}/", 1, **state)


def judge(watch: services.ClusterWatch, targets, up: set[str]) -> list[tuple]:
    probes = {t.host: services.Probe(ok=t.host in up) for t in targets if not t.paused}
    return [
        (e.get("host") or f"cluster {e['cluster_id']}", e["ok"])
        for e in watch.judge(targets, probes)
    ]


def test_a_cluster_service_is_down_after_three_sweeps_and_back_at_once():
    watch = services.ClusterWatch()
    both = [target("a.lab"), target("b.lab")]
    assert judge(watch, both, {"a.lab", "b.lab"}) == []
    assert judge(watch, both, {"b.lab"}) == []
    assert judge(watch, both, {"b.lab"}) == []
    assert judge(watch, both, {"b.lab"}) == [("a.lab", False)]
    assert judge(watch, both, {"b.lab"}) == []
    assert judge(watch, both, {"a.lab", "b.lab"}) == [("a.lab", True)]


def test_a_cluster_service_that_never_answered_is_not_an_outage():
    watch = services.ClusterWatch()
    for _ in range(6):
        assert judge(watch, [target("a.lab"), target("b.lab")], {"b.lab"}) == []


def test_paused_and_starting_workloads_say_nothing():
    """What a backup does: every workload to zero, copy, and up again."""
    watch = services.ClusterWatch()
    names = ["a.lab", "b.lab", "c.lab"]
    everything = set(names)
    assert judge(watch, [target(n) for n in names], everything) == []
    # Caught between the scale-down and the inventory: one stray failure.
    assert judge(watch, [target(n) for n in names], set()) == []
    for _ in range(100):
        assert judge(watch, [target(n, paused=True) for n in names], set()) == []
    for _ in range(5):
        assert judge(watch, [target(n, settled=False) for n in names], set()) == []
    assert judge(watch, [target(n) for n in names], everything) == []


def test_a_whole_cluster_down_is_one_event():
    watch = services.ClusterWatch()
    names = [f"{c}.lab" for c in "abcd"]
    every = [target(n) for n in names]
    judge(watch, every, set(names))
    assert judge(watch, every, set()) == []
    assert judge(watch, every, set()) == []
    assert judge(watch, every, set()) == [("cluster 1", False)]
    assert judge(watch, every, set()) == []
    # Back, except for one: that one is now its own news.
    assert judge(watch, every, set(names[1:])) == [("cluster 1", True), ("a.lab", False)]
    assert judge(watch, every, set(names)) == [("a.lab", True)]


def test_an_outage_told_before_a_restart_still_gets_its_recovery(client):
    from app.db import session_scope
    from app.models import NotifyState

    with session_scope() as session:
        session.add(NotifyState(tag="endpoint:a.lab", status="fail", topic="endpoint.status"))
        session.add(NotifyState(tag="endpoint:b.lab", status="ok", topic="endpoint.status"))
    watch = services.ClusterWatch()
    with session_scope() as session:
        watch.load(session)
    assert judge(watch, [target("a.lab"), target("b.lab")], {"a.lab", "b.lab"}) == [("a.lab", True)]


def seed_cluster() -> None:
    import json

    from app.db import session_scope
    from app.models import K8sCluster, K8sIngress, K8sWorkload, now_ts

    with session_scope() as session:
        cluster = K8sCluster(name="k3s", api_url="https://x:6443", status="ok", last_sync=now_ts())
        session.add(cluster)
        session.flush()
        for name, backend, want, ready in (
            ("web", "web", 1, 1),
            ("asleep", "asleep-svc", 0, 0),
            ("starting", "starting", 1, 0),
        ):
            session.add(
                K8sWorkload(
                    cluster_id=cluster.id,
                    kind="deployment",
                    namespace="apps",
                    name=name,
                    replicas_desired=want,
                    replicas_ready=ready,
                )
            )
            session.add(
                K8sIngress(
                    cluster_id=cluster.id,
                    namespace="apps",
                    name=name,
                    hosts_json=json.dumps([f"{name}.lab"]),
                    backends_json=json.dumps([backend]),
                    tls=True,
                )
            )


def test_cluster_hosts_know_what_is_behind(client):
    from app.db import session_scope
    from app.models import K8sCluster

    seed_cluster()
    with session_scope() as session:
        found = {h.host: (h.paused, h.settled) for h in services.cluster_hosts(session)}
    assert found == {
        "web.lab": (False, True),
        "asleep.lab": (True, True),
        "starting.lab": (False, False),
    }
    # An inventory from before an outage explains nothing by itself.
    with session_scope() as session:
        session.query(K8sCluster).one().last_sync = 1
    with session_scope() as session:
        assert not any(h.paused or h.settled for h in services.cluster_hosts(session))


def test_sweep_probes_the_ingresses_and_the_report_says_so(client, monkeypatch):
    seed_cluster()
    asked: list[str] = []

    def responder(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200)

    monkeypatch.setattr(services, "transport", httpx.MockTransport(responder))
    services.reset()
    asyncio.run(services.sweep_once(EventBus()))
    assert sorted(asked) == ["https://starting.lab/", "https://web.lab/"]

    rows = {i["host"]: i for i in client.get("/api/v1/gateway/report").json()["ingresses"]}
    assert rows["web.lab"]["check"]["ok"] is True and rows["web.lab"]["paused"] is False
    assert rows["asleep.lab"]["check"] is None and rows["asleep.lab"]["paused"] is True
    services.reset()


def test_one_warning_per_certificate(client, monkeypatch):
    import time as clock

    expires = clock.strftime("%b %d %H:%M:%S %Y GMT", clock.gmtime(clock.time() + 6.5 * 86400))
    peer = {
        "notAfter": expires,
        "serialNumber": "0A",
        "subjectAltName": (("DNS", "*.lab"), ("DNS", "lab")),
    }
    cert = services.read_cert(peer, "a.lab")
    assert (cert.days, cert.serial, cert.name) == (6, "0A", "*.lab")
    assert services.read_cert(peer, "lab").name == "lab"
    assert services.read_cert({}, "a.lab") is None

    monkeypatch.setattr("app.api.gateway._diagnose", lambda s, d: ([ROUTE_OK, ROUTE_DOWN], []))

    async def probe(_client, _url):
        return services.Probe(ok=True, status=200, latency_ms=1.0, cert=cert)

    monkeypatch.setattr(services, "probe", probe)
    services.reset()
    bus = EventBus()
    queue = bus.subscribe()
    asyncio.run(services.sweep_once(bus))
    asyncio.run(services.sweep_once(bus))
    assert queue.qsize() == 1
    assert queue.get_nowait().data["host"] == "*.lab"

    from app.notify import catalog

    spec = catalog.get("endpoint.status")
    old, new = ({"kind": "cert", "host": "*.lab", "serial": s} for s in ("0A", "0B"))
    assert spec.tag(old) != spec.tag(new)
    services.reset()
