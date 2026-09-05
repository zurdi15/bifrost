"""The snapshot endpoint is single-flight cached: every client re-snapshots
on the same bus events, so a burst must cost one build, not one per phone."""

from app.api import nodes as nodes_api


def test_snapshot_burst_builds_once(client, monkeypatch):
    calls = {"n": 0}
    real = nodes_api._build_snapshot

    def counting(request, session):
        calls["n"] += 1
        return real(request, session)

    monkeypatch.setattr(nodes_api, "_build_snapshot", counting)
    first = client.get("/api/v1/snapshot").json()
    for _ in range(5):
        assert client.get("/api/v1/snapshot").json() == first
    assert calls["n"] == 1

    # TTL over but nothing happened on the bus: still the cached payload.
    monkeypatch.setattr(nodes_api, "SNAPSHOT_TTL_S", 0.0)
    assert client.get("/api/v1/snapshot").json() == first
    assert calls["n"] == 1

    # Something happened → the next request rebuilds.
    client.app.state.bus.publish("node.status", {"uuid": "x", "status": "online"})
    client.get("/api/v1/snapshot")
    assert calls["n"] == 2
