import httpx

from app.api import icons


def make_transport(entries: list[dict], calls: list[int]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json=entries)

    return httpx.MockTransport(handler)


INDEX = [
    {"Name": "Pi-hole", "Reference": "pi-hole", "SVG": "Yes"},
    {"Name": "RomM", "Reference": "romm", "SVG": "Yes"},
    {"Name": "Home Assistant", "Reference": "home-assistant", "SVG": "No", "PNG": "Yes"},
]


def reset_cache() -> None:
    icons._index = {}
    icons._fetched_at = None
    icons._retry_at = None


def test_resolve_flattens_both_sides(client, monkeypatch):
    reset_cache()
    calls: list[int] = []
    monkeypatch.setattr(icons, "transport", make_transport(INDEX, calls))

    got = client.get(
        "/api/v1/icons", params={"names": "pihole,PiHole,romm,home_assistant,nope"}
    ).json()
    # Container 'pihole' matches the canonical 'pi-hole' reference.
    assert got["pihole"] == f"{icons.CDN_BASE}/svg/pi-hole.svg"
    assert got["PiHole"] == got["pihole"]
    assert got["romm"] == f"{icons.CDN_BASE}/svg/romm.svg"
    # No SVG available → png URL.
    assert got["home_assistant"] == f"{icons.CDN_BASE}/png/home-assistant.png"
    assert got["nope"] is None

    # Second request is served from the cached index.
    client.get("/api/v1/icons", params={"names": "romm"})
    assert len(calls) == 1


def test_resolve_survives_index_failure(client, monkeypatch):
    reset_cache()
    monkeypatch.setattr(
        icons, "transport", httpx.MockTransport(lambda r: httpx.Response(500))
    )
    got = client.get("/api/v1/icons", params={"names": "romm"}).json()
    assert got == {"romm": None}
    assert client.get("/api/v1/icons", params={"names": ""}).json() == {}


def test_service_favicon_falls_back_to_the_service_ui(client, monkeypatch):
    import json

    from tests.conftest import agent_headers, hello_frame
    from tests.test_containers import ROMM, containers_full_frame

    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        if request.url.path == "/favicon.svg":
            return httpx.Response(200, content=b"<svg/>", headers={"content-type": "image/svg+xml"})
        return httpx.Response(404)

    monkeypatch.setattr(icons, "transport", httpx.MockTransport(handler))
    icons._service_cache.clear()

    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(
            containers_full_frame(
                1,
                [
                    {
                        **ROMM,
                        "container_id": "abc123",
                        "name": "myapp",
                        "image": "ghcr.io/me/myapp:1",
                        "ports": [],
                        "labels": {"bifrost.url": "https://myapp.example.net/admin/"},
                    },
                    {
                        **ROMM,
                        "container_id": "def456",
                        "name": "nolink",
                        "image": "ghcr.io/me/nolink:1",
                        "ports": [],
                        "labels": {},
                    },
                ],
            )
        )
    assert node_uuid

    got = client.get("/api/v1/icons/service/abc123")
    assert got.status_code == 200 and got.content == b"<svg/>"
    # Fetched from the card's origin (the subpath is not the favicon's home)…
    assert hits[0] == "https://myapp.example.net/favicon.svg"
    # …and served from cache afterwards.
    client.get("/api/v1/icons/service/abc123")
    assert len(hits) == 1

    # No URL → nothing to fetch; unknown card → 404 too, without any request.
    assert client.get("/api/v1/icons/service/def456").status_code == 404
    assert client.get("/api/v1/icons/service/nope").status_code == 404
    assert len(hits) == 1
