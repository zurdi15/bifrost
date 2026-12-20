"""Docker deploys from image changes, through the real agent WebSocket."""

import json
import time

from app.ingest.images import is_hub_image
from tests.conftest import agent_headers, hello_frame
from tests.test_containers import containers_full_frame

ROMM = {
    "container_id": "c1",
    "name": "romm",
    "image": "rommapp/romm:3.9.0",
    "state": "running",
    "labels": {},
    "compose": {"project": "media", "service": "romm", "working_dir": "/srv/media"},
    "image_digest": "rommapp/romm@sha256:aaa",
}


def drain(queue) -> list:
    return [queue.get_nowait() for _ in range(queue.qsize())]


def deploys(queue, timeout: float = 3.0) -> list[dict]:
    """Waits for the first deploy.finished; pass a short timeout to check none."""
    deadline = time.time() + timeout
    out: list[dict] = []
    while time.time() < deadline:
        out += [e.data for e in drain(queue) if e.topic == "deploy.finished"]
        if out:
            return out
        time.sleep(0.03)
    return out


def test_image_changes(client):
    queue = client.portal.call(lambda: client.app.state.bus.subscribe())
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame("jotun"))
        json.loads(ws.receive_text())
        seq = 0

        def send(containers: list[dict]) -> None:
            nonlocal seq
            seq += 1
            ws.send_text(containers_full_frame(seq, containers))

        send([ROMM])  # first sight: silent
        assert deploys(queue, 0.3) == []

        send([dict(ROMM, container_id="c2", image="rommapp/romm:3.10.0")])  # recreated, new tag
        (change,) = deploys(queue)
        assert change["from_image"] == "rommapp/romm:3.9.0"
        assert change["to_image"] == "rommapp/romm:3.10.0"
        assert change["version"] == "3.10.0" and change["project"] == "media"
        assert change["node_name"] == "jotun" and change["digest_only"] is False

        same_tag = dict(ROMM, container_id="c3", image="rommapp/romm:3.10.0")
        send([dict(same_tag, image_digest="rommapp/romm@sha256:bbb")])  # digest only
        (change,) = deploys(queue)
        assert change["digest_only"] is True

        send([])  # removed…
        send([dict(same_tag, container_id="c4", image="rommapp/romm:3.11.0")])  # …and back
        (change,) = deploys(queue)
        assert change["from_image"] == "rommapp/romm:3.10.0"

        hub = {"container_id": "h", "name": "bifrost-hub", "state": "running", "labels": {}}
        agent = {
            "container_id": "a",
            "name": "bifrost-agent",
            "state": "running",
            "labels": {"bifrost.hide": "true"},
        }
        send(
            [
                dict(hub, image="ghcr.io/x/bifrost-hub:0.35.0"),
                dict(agent, image="ghcr.io/x/bifrost-agent:0.35.0"),
            ]
        )
        send(
            [
                dict(hub, image="ghcr.io/x/bifrost-hub:0.36.0"),
                dict(agent, image="ghcr.io/x/bifrost-agent:0.36.0"),
            ]
        )
        (change,) = deploys(queue)  # the hidden agent counts, the hub does not
        assert change["name"] == "bifrost-agent"

        send([dict(ROMM, container_id="c5", image="rommapp/romm:9", state="exited")])
        assert deploys(queue, 0.3) == []  # not running: ignored


def test_is_hub_image():
    assert is_hub_image("ghcr.io/zurdi15/bifrost-hub:0.35.0")
    assert is_hub_image("bifrost-hub@sha256:abc")
    assert not is_hub_image("ghcr.io/x/bifrost-agent:1")
