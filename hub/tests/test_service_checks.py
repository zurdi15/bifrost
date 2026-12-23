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
    services.results.clear()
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

    services.results.clear()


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
    services.results.clear()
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

    services.results.clear()
