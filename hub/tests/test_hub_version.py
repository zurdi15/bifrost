"""hub.upgraded once per version change; /health reports the version;
the heartbeat pings and survives errors."""

import asyncio
import time

import httpx
from fastapi.testclient import TestClient

from app.bus import EventBus
from app.config import settings
from app.notify import channels, heartbeat
from app.notify.version import check_upgrade


def test_version_strip_and_health(client, monkeypatch):
    monkeypatch.setattr(settings, "version", "v0.35.0")
    assert settings.hub_version == "0.35.0"
    assert client.get("/api/v1/health").json() == {"status": "ok", "version": "0.35.0", "api": 1}
    monkeypatch.setattr(settings, "version", "dev")
    assert client.get("/api/v1/health").json()["version"] == "dev"


def test_upgrade_announced_once(client, monkeypatch):
    bus = EventBus()
    queue = bus.subscribe()
    monkeypatch.setattr(settings, "version", "dev")
    assert check_upgrade(bus) is None  # dev never announces nor stores
    monkeypatch.setattr(settings, "version", "0.34.12")
    assert check_upgrade(bus) is None  # first known version: stored only
    monkeypatch.setattr(settings, "version", "v0.35.0")
    assert check_upgrade(bus) == {"from": "0.34.12", "to": "0.35.0"}
    assert check_upgrade(bus) is None  # same version again
    assert [queue.get_nowait().topic for _ in range(queue.qsize())] == ["hub.upgraded"]


def test_upgrade_reaches_the_inbox_on_startup(tmp_path, monkeypatch):
    """Published from the lifespan before the engine task first runs: the
    pre-subscribed queue must still deliver it (seeded hub.upgraded rule)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from app.main import create_app

    monkeypatch.setattr(settings, "version", "0.34.12")
    with TestClient(create_app()):
        pass
    monkeypatch.setattr(settings, "version", "0.35.0")
    with TestClient(create_app()) as client:
        deadline = time.time() + 3
        items: list = []
        while time.time() < deadline and not items:
            items = client.get("/api/v1/notifications").json()["items"]
            time.sleep(0.03)
        assert [i["title"] for i in items] == ["bifrost 0.35.0 deployed"]


def test_heartbeat_pings_and_survives(monkeypatch):
    hits: list[str] = []
    fail = {"on": True}

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        return httpx.Response(500 if fail["on"] else 200)

    monkeypatch.setattr(channels, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(settings, "heartbeat_url", "https://hc.example/ping/x")
    monkeypatch.setattr(settings, "heartbeat_ping_interval_s", 0)
    monkeypatch.setattr(heartbeat, "MIN_INTERVAL_S", 0.01)

    async def scenario():
        task = asyncio.create_task(heartbeat.heartbeat_loop())
        await asyncio.sleep(0.05)
        fail["on"] = False
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(scenario())
    assert len(hits) >= 3 and set(hits) == {"https://hc.example/ping/x"}


def test_heartbeat_disabled_without_url(monkeypatch):
    monkeypatch.setattr(settings, "heartbeat_url", "")
    asyncio.run(asyncio.wait_for(heartbeat.heartbeat_loop(), 1))


def test_dead_mans_switch_interval_is_not_the_agents_heartbeat():
    """F16's ping interval once shadowed the agents' heartbeat (15 → 60 s, so a dead node
    took three minutes to go offline). Two settings, two defaults."""
    from app.config import Settings

    fresh = Settings()
    assert fresh.heartbeat_interval_s == 15
    assert fresh.heartbeat_ping_interval_s == 60
