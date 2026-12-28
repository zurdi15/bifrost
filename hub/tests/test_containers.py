import json
import time

from tests.conftest import agent_headers, hello_frame


def containers_full_frame(seq: int, containers: list[dict]) -> str:
    return json.dumps(
        {"t": "containers_full", "seq": seq, "ts": int(time.time()), "containers": containers}
    )


ROMM = {
    "container_id": "abc123",
    "name": "romm",
    "image": "ghcr.io/rommapp/romm:4.6",
    "state": "running",
    "health": "healthy",
    "ports": ["8085:8080/tcp"],
    "labels": {
        "bifrost.url": "https://romm.example",
        "bifrost.group": "media",
        "bifrost.hide": "false",
    },
    "started_at": 1700000000,
}

PIHOLE = {
    "container_id": "def456",
    "name": "pihole",
    "image": "pihole/pihole",
    "state": "exited",
    "health": "",
    "ports": [],
    "labels": {"bifrost.hide": "true"},
    "started_at": 0,
}


def wait_for(cond, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = cond()
        if result:
            return result
        time.sleep(0.03)
    raise AssertionError("condition not met")


def test_containers_full_reconciles(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]

        ws.send_text(containers_full_frame(1, [ROMM, PIHOLE]))
        containers = wait_for(lambda: client.get("/api/v1/containers").json() or None)
        assert len(containers) == 2
        romm = next(c for c in containers if c["name"] == "romm")
        assert romm["state"] == "running"
        assert romm["health"] == "healthy"
        assert romm["meta"] == {"url": "https://romm.example", "group": "media", "hide": False}
        assert romm["node_uuid"] == node_uuid
        pihole = next(c for c in containers if c["name"] == "pihole")
        assert pihole["meta"]["hide"] is True

        # Next full without pihole → row deleted; romm state updated.
        stopped = dict(ROMM, state="exited", health="")
        ws.send_text(containers_full_frame(2, [stopped]))
        containers = wait_for(
            lambda: (lambda cs: cs if len(cs) == 1 and cs[0]["state"] == "exited" else None)(
                client.get("/api/v1/containers").json()
            )
        )
        assert containers[0]["name"] == "romm"


def test_container_event_recorded_and_snapshot_grouped(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]

        ws.send_text(containers_full_frame(1, [ROMM]))
        # The agent's own helper goes first: once romm's event is there, the
        # helper's would be too.
        for seq, name in ((2, "bifrost-helper-1798453350686737155"), (3, "romm")):
            ws.send_text(
                json.dumps(
                    {
                        "t": "container_event",
                        "seq": seq,
                        "ts": int(time.time()),
                        "action": "die",
                        "container": {"container_id": "abc123", "name": name, "image": "x"},
                    }
                )
            )

        events = wait_for(
            lambda: client.get("/api/v1/events", params={"kind": "container.event"}).json() or None
        )
        assert [e["payload"]["name"] for e in events] == ["romm"]
        assert events[0]["payload"]["action"] == "die"

        snap = client.get("/api/v1/snapshot").json()
        assert node_uuid in snap["containers"]
        assert snap["containers"][node_uuid][0]["name"] == "romm"


def test_service_override_meta(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_full_frame(1, [ROMM, PIHOLE]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)

        # Overrides win over labels; unset fields inherit them.
        updated = client.put(
            f"/api/v1/containers/{node_uuid}/romm/meta",
            json={"name": "RomM", "icon": "🎮", "url": "https://romm.zurdi.dev"},
        ).json()
        assert updated["meta"]["name"] == "RomM"
        assert updated["meta"]["icon"] == "🎮"
        assert updated["meta"]["url"] == "https://romm.zurdi.dev"
        assert updated["meta"]["group"] == "media"  # inherited from labels

        # hide=false un-hides a label-hidden service.
        updated = client.put(
            f"/api/v1/containers/{node_uuid}/pihole/meta", json={"hide": False}
        ).json()
        assert updated["meta"]["hide"] is False

        # Overrides are keyed by name: they survive container recreation.
        recreated = dict(ROMM, container_id="zzz999")
        ws.send_text(containers_full_frame(2, [recreated, PIHOLE]))
        containers = wait_for(
            lambda: (lambda cs: cs if any(c["id"] == "zzz999" for c in cs) else None)(
                client.get("/api/v1/containers").json()
            )
        )
        romm = next(c for c in containers if c["name"] == "romm")
        assert romm["meta"]["name"] == "RomM"

        # An all-empty body clears the override back to label meta.
        cleared = client.put(
            f"/api/v1/containers/{node_uuid}/romm/meta",
            json={"name": "", "icon": "", "url": ""},
        ).json()
        assert cleared["meta"] == {"url": "https://romm.example", "group": "media", "hide": False}

    assert client.put("/api/v1/containers/nope/romm/meta", json={}).status_code == 404


def test_override_repeating_labels_collapses(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_full_frame(1, [ROMM]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)

        # Saving the customize form untouched resends the merged meta verbatim.
        # None of it is an override, so nothing may be stored...
        updated = client.put(
            f"/api/v1/containers/{node_uuid}/romm/meta",
            json={"url": "https://romm.example", "group": "media", "hide": False},
        ).json()
        assert updated["meta"] == {
            "url": "https://romm.example",
            "group": "media",
            "hide": False,
        }

        # ...otherwise a sticky hide=false would make this label change a no-op.
        relabeled = dict(ROMM, labels=dict(ROMM["labels"], **{"bifrost.hide": "true"}))
        ws.send_text(containers_full_frame(2, [relabeled]))
        wait_for(
            lambda: (lambda cs: cs if cs and cs[0]["meta"]["hide"] is True else None)(
                client.get("/api/v1/containers").json()
            )
        )


def test_container_stats_applied(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        ws.receive_text()
        ws.send_text(containers_full_frame(1, [ROMM]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)

        ws.send_text(
            json.dumps(
                {
                    "t": "container_stats",
                    "seq": 2,
                    "ts": int(time.time()),
                    "stats": [
                        {
                            "container_id": "abc123",
                            "cpu_pct": 12.5,
                            "mem_bytes": 200 * 1024 * 1024,
                            "mem_pct": 19.5,
                        },
                        # Unknown id (container recreated meanwhile): ignored.
                        {"container_id": "gone", "cpu_pct": 1.0},
                    ],
                }
            )
        )
        romm = wait_for(
            lambda: (lambda cs: cs[0] if cs and cs[0]["cpu_pct"] is not None else None)(
                client.get("/api/v1/containers").json()
            )
        )
        assert romm["cpu_pct"] == 12.5
        assert romm["mem_bytes"] == 200 * 1024 * 1024
        assert romm["mem_pct"] == 19.5


def test_containers_filter_by_node(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_full_frame(1, [ROMM]))
        wait_for(lambda: client.get("/api/v1/containers").json() or None)

    assert client.get("/api/v1/containers", params={"node": node_uuid}).json()[0]["name"] == "romm"
    assert client.get("/api/v1/containers", params={"node": "nope"}).json() == []


def test_supervised_containers_are_not_services(client, monkeypatch):
    """Home Assistant OS: the Supervisor's containers belong to the machine.
    Hidden, unrouted and out of the updates; the same image run by hand is an
    ordinary service."""
    from app.config import settings
    from app.registry import sweep

    monkeypatch.setattr(settings, "service_domain", "home.example")
    managed = {"supervisor_managed": "", "io.hass.type": "app"}

    def container(name: str, labels: dict) -> dict:
        return dict(ROMM, container_id=name, name=name, image=f"example/{name}:1.0", labels=labels)

    frame = [
        container("app_ssh", managed),
        container("hassio_supervisor", {"io.hass.type": "supervisor"}),
        container("app_shown", {**managed, "bifrost.hide": "false"}),
        container("plain_ha", {"io.hass.type": "core"}),
    ]
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_full_frame(1, frame))
        cards = wait_for(lambda: client.get("/api/v1/containers").json() or None)

        hidden = {c["name"]: c["meta"].get("hide", False) for c in cards}
        assert hidden == {
            "app_ssh": True,
            "hassio_supervisor": True,
            "app_shown": False,
            "plain_ha": False,
        }
        assert [r["container"] for r in client.get("/api/v1/gateway/routes").json()] == ["plain_ha"]
        assert [u["name"] for u in client.get("/api/v1/updates").json()] == ["plain_ha"]
        assert [i["ref"] for i in sweep.running_images()] == ["example/plain_ha:1.0"]

        # The user can still bring one back from the UI.
        client.put(
            f"/api/v1/containers/{node_uuid}/app_ssh/meta", json={"hide": False}
        ).raise_for_status()
        shown = {
            c["name"]: c["meta"]["hide"]
            for c in client.get("/api/v1/containers").json()
            if c["name"] == "app_ssh"
        }
        assert shown == {"app_ssh": False}
