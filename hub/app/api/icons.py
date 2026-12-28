"""Zero-config service icons: names are matched against the selfh.st icon
index (https://selfh.st/icons/, ~3k self-hosted apps), proxied and cached by
the hub so the browser only ever fetches the final image. Matching flattens
both sides (lowercase, alphanumerics only), so container 'pihole' finds the
canonical 'pi-hole' reference.
"""

import contextlib
import logging
import re
import time
from html.parser import HTMLParser

import httpx
from fastapi import APIRouter, Query

logger = logging.getLogger("bifrost.icons")

router = APIRouter()

INDEX_URL = "https://cdn.jsdelivr.net/gh/selfhst/icons/index.json"
CDN_BASE = "https://cdn.jsdelivr.net/gh/selfhst/icons"
CACHE_TTL_S = 24 * 3600
RETRY_AFTER_S = 300
MAX_NAMES = 100

# Injectable for tests.
transport: httpx.AsyncBaseTransport | None = None

_flatten = re.compile(r"[^a-z0-9]+")

# flat key → icon URL. None sentinels: time.monotonic() starts near 0 on a
# freshly booted host, so 0.0 would read as "just fetched/failed".
_index: dict[str, str] = {}
_fetched_at: float | None = None
_retry_at: float | None = None


def flatten(name: str) -> str:
    return _flatten.sub("", name.lower())


def _build_index(entries: list[dict]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for entry in entries:
        reference = entry.get("Reference") or ""
        if not reference:
            continue
        ext = "svg" if entry.get("SVG") == "Yes" else "png"
        url = f"{CDN_BASE}/{ext}/{reference}.{ext}"
        for key in (flatten(reference), flatten(entry.get("Name") or "")):
            if key and key not in mapping:
                mapping[key] = url
    return mapping


async def _load_index() -> dict[str, str]:
    global _index, _fetched_at, _retry_at
    now = time.monotonic()
    if _index and _fetched_at is not None and now - _fetched_at < CACHE_TTL_S:
        return _index
    if _retry_at is not None and now < _retry_at:
        return _index  # possibly stale — better than hammering the CDN
    try:
        async with httpx.AsyncClient(timeout=15, transport=transport) as client:
            response = await client.get(INDEX_URL)
            response.raise_for_status()
            entries = response.json()
    except Exception as exc:
        logger.warning("icon index fetch failed: %s", exc)
        _retry_at = now + RETRY_AFTER_S
        return _index
    _index = _build_index(entries)
    _fetched_at, _retry_at = now, None
    return _index


@router.get("/icons")
async def resolve_icons(
    names: str = Query("", max_length=4000),
) -> dict[str, str | None]:
    """Comma-separated names → icon URL or null, in one round-trip."""
    requested = [n.strip() for n in names.split(",") if n.strip()][:MAX_NAMES]
    if not requested:
        return {}
    index = await _load_index()
    return {name: index.get(flatten(name)) for name in requested}


# ── Portal favicons: the node UI itself is the icon source ──────────────────
# uuid → (expires_at, media_type, bytes) — None body caches the miss.
_portal_cache: dict[str, tuple[float, str | None, bytes | None]] = {}

FAVICON_PATHS = ("/favicon.svg", "/favicon.ico", "/favicon.png")
# An opaque square for iOS to round off: better than nothing, and only that.
TOUCH_ICON_PATH = "/apple-touch-icon.png"
SHELL_PAGES = 2  # the UI's own page, plus the one its splash screen opens
MAX_DECLARED = 3


def _portal_base(session, node) -> str | None:  # noqa: ANN001
    from sqlalchemy import select

    from app.api.gateway import _endpoint_upstream
    from app.models import EndpointCheck

    if node.kind == "endpoint":
        checks = list(
            session.scalars(select(EndpointCheck).where(EndpointCheck.node_id == node.id))
        )
        upstream = _endpoint_upstream(checks)
        if upstream is None:
            return None
        return f"http://{upstream[0]}:{upstream[1]}"
    if node.ui_port:
        return f"http://{node.name}:{node.ui_port}"
    return None


class _Shell(HTMLParser):
    """What a page's markup says about its icon and about moving elsewhere."""

    def __init__(self) -> None:
        super().__init__()
        self.icons: list[tuple[int, str]] = []  # (preference, href)
        self.refresh: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {name: value or "" for name, value in attrs}
        if tag == "meta" and a.get("http-equiv", "").lower() == "refresh":
            match = re.search(r"url\s*=\s*['\"]?([^'\"]+)", a.get("content", ""), re.IGNORECASE)
            self.refresh = match.group(1).strip() if match else None
        if tag != "link" or not a.get("href"):
            return
        rels = a.get("rel", "").lower().split()
        touch = "apple-touch-icon" in rels
        # mask-icon is a one-colour silhouette for Safari, not the icon.
        if "icon" in rels or touch:
            self.icons.append((_preference(a, touch), a["href"]))


def _preference(link: dict[str, str], touch: bool) -> int:
    """A vector beats any bitmap; among those, the largest. Touch icons go
    after every real one (see TOUCH_ICON_PATH)."""
    path = link["href"].split("?")[0].lower()
    vector = (
        "svg" in link.get("type", "") or path.endswith(".svg") or path.startswith("data:image/svg")
    )
    if vector and not touch:
        return 1_000_000
    widths = [int(w) for w in re.findall(r"(\d+)x\d+", link.get("sizes", "").lower())]
    width = max(widths, default=0)
    return width - 1_000_000 if touch else width


def _inline(href: str) -> tuple[bytes, str] | None:
    """An icon written into the page itself: data:image/…[;base64],…"""
    from base64 import b64decode
    from urllib.parse import unquote_to_bytes

    head, comma, data = href[len("data:") :].partition(",")
    kind, *params = head.split(";")
    if not comma or not kind.startswith("image/"):
        return None
    try:
        body = b64decode(unquote_to_bytes(data)) if "base64" in params else unquote_to_bytes(data)
    except ValueError:
        return None
    return (body, kind) if body else None


_js_redirect = re.compile(
    r"""location(?:\.href)?\s*=\s*["']([^"']+)["']"""
    r"""|location\.(?:replace|assign)\(\s*["']([^"']+)["']"""
)


def _moves_to(shell: _Shell, page: httpx.Response) -> str | None:
    """Where a splash page sends the browser by itself. Same host only: the
    hub fetches a service's own UI, not whatever that page points at."""
    script = _js_redirect.search(page.text)
    target = shell.refresh or (script and (script.group(1) or script.group(2)))
    if not target:
        return None
    url = page.url.join(target)
    same = url.host == page.url.host and url.port == page.url.port
    return str(url) if same and url != page.url else None


async def _fetch_favicon(client: httpx.AsyncClient, base: str) -> tuple[bytes | None, str | None]:
    """The favicon a web UI at `base` serves: the well-known root paths first,
    then whatever its shell page declares in <link rel=icon> — or the page a
    splash screen moves on to — and its touch icon if there is no other."""

    async def image(url: str | httpx.URL) -> tuple[bytes, str] | None:
        with contextlib.suppress(httpx.HTTPError, httpx.InvalidURL):
            response = await client.get(url)
            kind = response.headers.get("content-type", "")
            if response.status_code == 200 and response.content and "text/html" not in kind:
                return response.content, kind or "image/x-icon"
        return None

    for path in FAVICON_PATHS:
        if found := await image(base + path):
            return found
    url: str | None = base + "/"
    with contextlib.suppress(httpx.HTTPError, httpx.InvalidURL):
        for _ in range(SHELL_PAGES):
            page = await client.get(url)
            shell = _Shell()
            shell.feed(page.text)
            for _, href in sorted(shell.icons, key=lambda icon: -icon[0])[:MAX_DECLARED]:
                inline = href.startswith("data:")
                found = _inline(href) if inline else await image(page.url.join(href))
                if found:
                    return found
            url = _moves_to(shell, page)
            if shell.icons or url is None:
                break
    return await image(base + TOUCH_ICON_PATH) or (None, None)


@router.get("/icons/portal/{uuid}")
async def portal_icon(uuid: str):  # noqa: ANN201
    from fastapi import HTTPException, Response
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Node

    cached = _portal_cache.get(uuid)
    if cached and cached[0] > time.monotonic():
        if cached[2] is None:
            raise HTTPException(status_code=404)
        return Response(content=cached[2], media_type=cached[1])

    with session_scope() as session:
        node = session.scalar(select(Node).where(Node.uuid == uuid))
        base = _portal_base(session, node) if node else None

    body: bytes | None = None
    media: str | None = None
    if base is not None:
        async with httpx.AsyncClient(
            timeout=6, transport=transport, verify=False, follow_redirects=True
        ) as client:
            body, media = await _fetch_favicon(client, base)
    _portal_cache[uuid] = (time.monotonic() + CACHE_TTL_S, media, body)
    if body is None:
        raise HTTPException(status_code=404)
    return Response(content=body, media_type=media)


# ── Service favicons: the service's own UI, when the icon index has nothing ──
# card id → (expires_at, media_type, bytes) — None body caches the miss.
_service_cache: dict[str, tuple[float, str | None, bytes | None]] = {}


def _service_card_origin(card_id: str) -> str | None:
    """scheme://host[:port] of the card's link, for docker, k8s and machine
    cards alike. The URL is hub state (labels, derivation, overrides), never
    caller input: the browser only names a card."""
    from urllib.parse import urlsplit

    from app.api.containers import containers_by_node
    from app.api.k8s import k8s_services_list
    from app.api.nodes import endpoint_services_list
    from app.db import session_scope

    with session_scope() as session:
        cards = [c for group in containers_by_node(session).values() for c in group]
        cards += k8s_services_list(session) + endpoint_services_list(session)
    for card in cards:
        if card.get("id") != card_id:
            continue
        parts = urlsplit((card.get("meta") or {}).get("url") or "")
        if parts.scheme in ("http", "https") and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
        return None
    return None


@router.get("/icons/service/{card_id}")
async def service_icon(card_id: str):  # noqa: ANN201
    """Fallback icon for a service card with a URL but no explicit icon and
    no selfh.st match: whatever favicon its own UI serves, proxied and cached
    (misses too) so the browser never fetches from the service directly."""
    from fastapi import HTTPException, Response

    cached = _service_cache.get(card_id)
    if cached and cached[0] > time.monotonic():
        if cached[2] is None:
            raise HTTPException(status_code=404)
        return Response(content=cached[2], media_type=cached[1])

    base = _service_card_origin(card_id)
    body: bytes | None = None
    media: str | None = None
    if base is not None:
        async with httpx.AsyncClient(
            timeout=6, transport=transport, verify=False, follow_redirects=True
        ) as client:
            body, media = await _fetch_favicon(client, base)
    _service_cache[card_id] = (time.monotonic() + CACHE_TTL_S, media, body)
    if body is None:
        raise HTTPException(status_code=404)
    return Response(content=body, media_type=media)
