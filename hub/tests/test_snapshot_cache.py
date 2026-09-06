"""The snapshot endpoint is bus-seq cached: every client re-snapshots on the
same bus events, so an event must cost one build, not one per phone — and a
mutation (which bumps the bus) must never be served stale."""

from app.api import nodes as nodes_api


def test_snapshot_collapses_per_event_fanout_and_refreshes_on_change(client, monkeypatch):
    calls = {"n": 0}
    real = nodes_api._build_snapshot

    def counting(request, session):
        calls["n"] += 1
        return real(request, session)

    monkeypatch.setattr(nodes_api, "_build_snapshot", counting)

    # A burst of identical GETs with nothing happening on the bus → one build.
    first = client.get("/api/v1/snapshot").json()
    for _ in range(5):
        assert client.get("/api/v1/snapshot").json() == first
    assert calls["n"] == 1

    # Something happened on the bus → the next request rebuilds immediately,
    # so a change is never served stale.
    client.app.state.bus.publish("node.status", {"uuid": "x", "status": "online"})
    client.get("/api/v1/snapshot")
    assert calls["n"] == 2
