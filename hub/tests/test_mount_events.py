"""Mount events (F21): a mount point that disappears, hangs or comes back is
an event on the bus, published by the agent socket after apply_fs."""

import json
import time

from app.ingest import handlers
from app.ingest import protocol as proto
from app.notify.render import render
from tests.conftest import agent_headers, hello_frame


def mount(point: str, stale: bool = False) -> proto.FsMountInfo:
    return proto.FsMountInfo(
        mountpoint=point,
        device=f"nas:{point}",
        fstype="nfs",
        total_bytes=100,
        used_bytes=50,
        stale=stale,
    )


def test_lost_stale_and_back(client):
    from app.db import session_scope
    from app.models import Node

    with session_scope() as session:
        node = Node(uuid="n-1", name="jotun", fingerprint="f")
        session.add(node)
        session.flush()
        node_id = node.id

    def apply(*mounts: proto.FsMountInfo) -> list[tuple[str, dict]]:
        events: list[tuple[str, dict]] = []
        with session_scope() as session:
            handlers.apply_fs(session, node_id, list(mounts), events)
        return events

    assert apply(mount("/"), mount("/mnt/nas")) == []  # first sight: nothing to say
    assert [t for t, _ in apply(mount("/"), mount("/mnt/nas", stale=True))] == ["fs.mount.stale"]
    [(topic, about)] = apply(mount("/"), mount("/mnt/nas"))
    assert topic == "fs.mount.recovered" and about["was"] == "stale"
    [(topic, about)] = apply(mount("/"))
    assert topic == "fs.mount.lost" and about == {
        "mountpoint": "/mnt/nas",
        "device": "nas:/mnt/nas",
        "fstype": "nfs",
    }
    assert apply(mount("/")) == []  # still gone: said once
    [(topic, about)] = apply(mount("/"), mount("/mnt/nas"))
    assert topic == "fs.mount.recovered" and about["was"] == "lost"
    assert apply(mount("/"), mount("/mnt/nas")) == []


def test_the_socket_publishes_them(client):
    bus = client.app.state.bus
    queue = bus.subscribe()
    now = int(time.time())

    def fs_frame(seq: int, mounts: list[dict]) -> str:
        return json.dumps({"t": "fs", "seq": seq, "ts": now, "mounts": mounts})

    nas = {"mountpoint": "/mnt/nas", "device": "nas:/v", "fstype": "nfs", "total_bytes": 10}
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(fs_frame(1, [nas]))
        ws.send_text(fs_frame(2, []))
        deadline = time.time() + 3
        lost = None
        while time.time() < deadline and lost is None:
            while not queue.empty():
                event = queue.get_nowait()
                if event.topic == "fs.mount.lost":
                    lost = event
            time.sleep(0.02)
    assert lost is not None
    assert lost.data["uuid"] == node_uuid and lost.data["mountpoint"] == "/mnt/nas"


def test_messages():
    data = {"uuid": "u", "node_name": "jotun", "mountpoint": "/mnt/nas", "device": "nas:/v"}
    lost = render("fs.mount.lost", data, "es")
    assert lost.title == "/mnt/nas desmontado en jotun" and lost.status == "fail"
    assert render("fs.mount.stale", data, "en").title == "/mnt/nas not responding on jotun"
    back = render("fs.mount.recovered", {**data, "was": "lost"}, "es")
    assert back.title == "/mnt/nas montado de nuevo en jotun" and back.status == "ok"
    assert back.tag == lost.tag  # replaces the alert on the phone
