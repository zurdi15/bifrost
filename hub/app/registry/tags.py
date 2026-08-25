"""Registry clients: tag listings and manifest digests, anonymous only.
Docker Hub has its own API; everything else is a plain OCI/v2 registry with
an anonymous pull token."""

import re

import httpx

MANIFEST_ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
PAGE_SIZE = 100
MAX_TAGS = 300

LINK_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')


class RateLimited(Exception):
    """The registry answered 429: stop the sweep, come back later."""


def split_image(ref: str) -> tuple[str, str, str] | None:
    """ "ghcr.io/x/y:1.2" → (registry, repo, tag). Untagged refs get `latest`;
    digest-pinned refs are not comparable → None."""
    if not ref or "@" in ref:
        return None
    name, sep, tag = ref.rpartition(":")
    if not sep or "/" in tag:
        name, tag = ref, "latest"
    first = name.split("/")[0]
    if "." in first or ":" in first or first == "localhost":
        registry, repo = first, name[len(first) + 1 :]
    else:
        registry, repo = "docker.io", name if "/" in name else f"library/{name}"
    if not repo:
        return None
    return registry, repo, tag


def image_key(ref: str) -> str | None:
    """The `image_tags.image` key: registry/repo without the tag."""
    parsed = split_image(ref)
    return f"{parsed[0]}/{parsed[1]}" if parsed else None


def _raise_for(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise RateLimited(str(response.url))
    response.raise_for_status()


async def _v2_headers(client: httpx.AsyncClient, registry: str, repo: str) -> dict[str, str]:
    """Anonymous pull token for a v2 registry (ghcr.io, Docker Hub's
    registry-1, …); empty headers when the registry hands none out."""
    if registry == "docker.io":
        auth_url, service = "https://auth.docker.io/token", "registry.docker.io"
    else:
        auth_url, service = f"https://{registry}/token", registry
    response = await client.get(
        auth_url, params={"scope": f"repository:{repo}:pull", "service": service}
    )
    if response.status_code == 429:
        raise RateLimited(auth_url)
    if response.status_code != 200:
        return {}
    token = response.json().get("token") or response.json().get("access_token") or ""
    return {"Authorization": f"Bearer {token}"} if token else {}


def _v2_host(registry: str) -> str:
    return "registry-1.docker.io" if registry == "docker.io" else registry


async def list_tags(client: httpx.AsyncClient, registry: str, repo: str) -> list[str]:
    """Up to MAX_TAGS tags. Docker Hub lists newest first; a v2 registry lists
    in its own (usually lexical) order."""
    tags: list[str] = []
    if registry == "docker.io":
        url: str | None = f"https://hub.docker.com/v2/repositories/{repo}/tags"
        params: dict | None = {"page_size": PAGE_SIZE, "ordering": "last_updated"}
        while url and len(tags) < MAX_TAGS:
            response = await client.get(url, params=params)
            _raise_for(response)
            data = response.json()
            tags.extend(t["name"] for t in data.get("results", []) if t.get("name"))
            url, params = data.get("next"), None
        return tags[:MAX_TAGS]
    headers = await _v2_headers(client, registry, repo)
    url = f"https://{_v2_host(registry)}/v2/{repo}/tags/list"
    params = {"n": PAGE_SIZE}
    while url and len(tags) < MAX_TAGS:
        response = await client.get(url, params=params, headers=headers)
        _raise_for(response)
        tags.extend(response.json().get("tags") or [])
        link = LINK_NEXT.search(response.headers.get("Link", ""))
        url, params = (httpx.URL(url).join(link.group(1)).__str__(), None) if link else (None, None)
    return tags[:MAX_TAGS]


async def head_digest(client: httpx.AsyncClient, registry: str, repo: str, tag: str) -> str | None:
    """Manifest digest of `tag` (the multi-arch index when there is one —
    what `RepoDigests` records on a pull)."""
    headers = {"Accept": MANIFEST_ACCEPT, **await _v2_headers(client, registry, repo)}
    response = await client.head(
        f"https://{_v2_host(registry)}/v2/{repo}/manifests/{tag}", headers=headers
    )
    if response.status_code == 429:
        raise RateLimited(str(response.url))
    if response.status_code != 200:
        return None
    return response.headers.get("Docker-Content-Digest") or None
