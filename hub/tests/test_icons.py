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
    monkeypatch.setattr(icons, "transport", httpx.MockTransport(lambda r: httpx.Response(500)))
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


def fetch(pages: dict[str, tuple[str, str]], base: str = "http://nas:1253"):
    """(icon found, URLs asked for) against a site serving only `pages`."""
    import asyncio

    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        kind, body = pages.get(str(request.url).split("?")[0], (None, ""))
        if kind is None:
            return httpx.Response(404, text="<html>", headers={"content-type": "text/html"})
        return httpx.Response(200, text=body, headers={"content-type": kind})

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=True
        ) as http:
            return await icons._fetch_favicon(http, base)

    return asyncio.run(run()), asked


HTML, SVG, PNG = "text/html", "image/svg+xml", "image/png"


def test_favicon_behind_a_splash_page():
    """A NAS portal whose root only shows "loading" and jumps with a script;
    the page it opens declares the icon in several formats."""
    splash = "<script>function go() { top.window.location.href = '/tos/'; }</script>"
    shell = """<link rel="shortcut icon" href="./tos.ico?" sizes="48x48">
        <link rel="shortcut icon" href="./tos.svg">
        <link rel="icon" type="image/png" sizes="32x32" href="img/32.png">
        <link rel="mask-icon" href="img/pinned.svg" color="#4DBA87">"""
    (body, kind), _ = fetch(
        {
            "http://nas:1253/": (HTML, splash),
            "http://nas:1253/tos/": (HTML, shell),
            "http://nas:1253/tos/tos.svg": (SVG, "<svg/>"),
            "http://nas:1253/tos/tos.ico": ("image/x-icon", "ico"),
        }
    )
    assert (body, kind) == (b"<svg/>", SVG)


def test_largest_declared_bitmap_wins_and_a_dead_link_is_skipped():
    shell = """<link rel="icon" sizes="16x16" href="/16.png"><link rel="icon" href="/gone.svg">
        <link rel="icon" sizes="32x32 96x96" href="/96.png">"""
    (body, _), _ = fetch(
        {
            "http://nas:1253/": (HTML, shell),
            "http://nas:1253/16.png": (PNG, "small"),
            "http://nas:1253/96.png": (PNG, "large"),
        }
    )
    assert body == b"large"


def test_a_splash_page_cannot_send_the_hub_elsewhere():
    for page in (
        "<script>location.replace('http://other/')</script>",
        '<meta http-equiv="refresh" content="0; url=http://nas:9000/admin">',
        "<script>location = '/'</script>",
    ):
        (body, _), asked = fetch({"http://nas:1253/": (HTML, page)})
        assert body is None
        assert all(url.startswith("http://nas:1253/") for url in asked)
        assert len(asked) == len(icons.FAVICON_PATHS) + 2  # its page, its touch icon


def test_touch_icons_are_the_last_resort():
    """They are opaque squares: the real icon wins however small it is."""
    shell = """<link rel="apple-touch-icon" sizes="180x180" href="/touch.png">
        <link rel="mask-icon" href="/mask.svg"><link rel="icon" href="/static/favicon.ico">"""
    site = {
        "http://nas:1253/": (HTML, shell),
        "http://nas:1253/touch.png": (PNG, "touch"),
        "http://nas:1253/apple-touch-icon.png": (PNG, "root touch"),
        "http://nas:1253/static/favicon.ico": ("image/x-icon", "real"),
    }
    assert fetch(site)[0][0] == b"real"
    del site["http://nas:1253/static/favicon.ico"]
    assert fetch(site)[0][0] == b"touch"
    del site["http://nas:1253/touch.png"]
    assert fetch(site)[0][0] == b"root touch"


def test_an_icon_written_into_the_page():
    for href, body in (
        ("data:image/svg+xml,%3Csvg%20xmlns=%27x%27/%3E", b"<svg xmlns='x'/>"),
        ("data:image/svg+xml;base64,PHN2Zy8+", b"<svg/>"),
    ):
        page = {"http://nas:1253/": (HTML, f'<link rel="icon" href="{href}">')}
        assert fetch(page)[0] == (body, SVG)
    for broken in ("data:text/html,<b>", "data:image/png;base64,x", "data:"):
        page = {"http://nas:1253/": (HTML, f'<link rel="icon" href="{broken}">')}
        assert fetch(page)[0] == (None, None)
