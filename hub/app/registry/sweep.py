"""The registry sweep: every running image's tags (and, for mutable tags,
the manifest digest) into `image_tags`, plus the in-memory view the card
serializers read. Read-only towards the world; `image.update` is published
when a service's best candidate changes."""

import asyncio
import json
import logging
import time

import httpx
from sqlalchemy import select

from app.bus import EventBus
from app.db import session_scope
from app.gitops.files import parse_ref
from app.ingest.handlers import is_supervised
from app.models import Container, ImageTag, K8sPod, K8sWorkload, Node
from app.registry import policies, semver
from app.registry import tags as registry_tags
from app.registry.tags import RateLimited, image_key, split_image

logger = logging.getLogger("bifrost.registry")

INTERVAL_S = 6 * 3600
STARTUP_DELAY_S = 90

# Injectable for tests.
transport: httpx.AsyncBaseTransport | None = None

# image key → {tag: digest|None}, mirrored from image_tags.
_tags: dict[str, dict[str, str | None]] = {}
# image key → last sweep that listed it.
_checked: dict[str, int] = {}
# target → best candidate last announced, so image.update fires once.
_announced: dict[str, tuple[str, str]] = {}
_sweeping = False
# A 429 doubles the next wait once.
_backoff_once = False


def load() -> None:
    with session_scope() as session:
        _tags.clear()
        _checked.clear()
        for row in session.scalars(select(ImageTag)):
            _tags.setdefault(row.image, {})[row.tag] = row.digest
            _checked[row.image] = max(_checked.get(row.image, 0), row.last_seen)


def tags_for(image_ref: str) -> dict[str, str | None]:
    key = image_key(image_ref)
    return _tags.get(key, {}) if key else {}


def checked_at(image_ref: str) -> int | None:
    key = image_key(image_ref)
    return _checked.get(key) if key else None


def sweeping() -> bool:
    return _sweeping


def running_images() -> list[dict]:
    """[{ref, target, digest}] for every service that runs an image."""
    out: list[dict] = []
    with session_scope() as session:
        for container, node in session.execute(
            select(Container, Node).join(Node, Container.node_id == Node.id)
        ).all():
            if container.image and not is_supervised(json.loads(container.labels_json or "{}")):
                out.append(
                    {
                        "ref": container.image,
                        "target": f"docker:{node.uuid}:{container.name}",
                        "digest": container.image_digest,
                    }
                )
        digests: dict[tuple, dict[str, str]] = {}
        from app.k8s.mapper import workload_of_pod

        for pod in session.scalars(select(K8sPod)):
            owner = workload_of_pod(
                {
                    "owner_kind": pod.owner_kind,
                    "owner_name": pod.owner_name,
                    "namespace": pod.namespace,
                }
            )
            if owner is None:
                continue
            for state in json.loads(pod.container_states_json or "[]"):
                if state.get("image") and state.get("image_digest"):
                    digests.setdefault((pod.cluster_id, *owner), {}).setdefault(
                        parse_ref(state["image"])[0], state["image_digest"]
                    )
        for workload in session.scalars(select(K8sWorkload)):
            key = (workload.cluster_id, workload.kind, workload.namespace, workload.name)
            target = (
                f"k8s:{workload.cluster_id}:{workload.kind}:{workload.namespace}:{workload.name}"
            )
            for ref in json.loads(workload.images_json or "[]"):
                out.append(
                    {
                        "ref": ref,
                        "target": target,
                        "digest": digests.get(key, {}).get(parse_ref(ref)[0]),
                    }
                )
    return out


def _wants_digest(ref: str, target: str) -> bool:
    tag = split_image(ref)
    if tag is None:
        return False
    if semver.parse_tag(tag[2]) is None:
        return True
    return policies.resolve(target)["track"] == "digest"


async def sweep_once(bus: EventBus | None = None) -> dict:
    """One pass over every running image. Returns {checked, updates}."""
    global _sweeping, _backoff_once
    if _sweeping:
        return {"checked": 0, "updates": 0, "skipped": True}
    _sweeping = True
    try:
        return await _sweep(bus)
    finally:
        _sweeping = False


async def _sweep(bus: EventBus | None) -> dict:
    global _backoff_once
    running = running_images()
    by_key: dict[str, list[dict]] = {}
    for entry in running:
        key = image_key(entry["ref"])
        if key:
            by_key.setdefault(key, []).append(entry)
    checked = 0
    now = int(time.time())
    async with httpx.AsyncClient(timeout=15, transport=transport) as client:
        try:
            for key in sorted(by_key):
                registry, repo, _ = split_image(by_key[key][0]["ref"])  # type: ignore[misc]
                try:
                    listed = await registry_tags.list_tags(client, registry, repo)
                except RateLimited:
                    raise
                except (httpx.HTTPError, ValueError) as exc:
                    logger.debug("tag list failed for %s: %s", key, exc)
                    continue
                digests: dict[str, str | None] = {}
                for entry in by_key[key]:
                    tag = split_image(entry["ref"])[2]  # type: ignore[index]
                    if tag in digests or not _wants_digest(entry["ref"], entry["target"]):
                        continue
                    try:
                        digests[tag] = await registry_tags.head_digest(client, registry, repo, tag)
                    except RateLimited:
                        raise
                    except (httpx.HTTPError, ValueError) as exc:
                        logger.debug("digest failed for %s:%s: %s", key, tag, exc)
                _store(key, listed, digests, now)
                checked += 1
        except RateLimited as exc:
            logger.warning("registry rate limit hit (%s): sweep stopped early", exc)
            _backoff_once = True
    updates = _announce(running, bus)
    if bus is not None:
        bus.publish("updates.swept", {"checked": checked, "updates": updates, "ts": now})
        _broadcast_cards(bus)
    return {"checked": checked, "updates": updates}


def _store(key: str, listed: list[str], digests: dict[str, str | None], now: int) -> None:
    with session_scope() as session:
        rows = {
            row.tag: row for row in session.scalars(select(ImageTag).where(ImageTag.image == key))
        }
        for tag in set(listed) | set(digests):
            row = rows.get(tag)
            if row is None:
                row = ImageTag(image=key, tag=tag, first_seen=now)
                session.add(row)
                rows[tag] = row
            row.last_seen = now
            if tag in digests and digests[tag]:
                row.digest = digests[tag]
        session.flush()
        _tags[key] = {tag: row.digest for tag, row in rows.items()}
    _checked[key] = now


def _announce(running: list[dict], bus: EventBus | None) -> int:
    from app.registry import latest_for

    count = 0
    for entry in running:
        tag, kind = latest_for(entry["ref"], entry["target"], entry["digest"])
        if tag is None or kind is None:
            _announced.pop(entry["target"], None)
            continue
        count += 1
        if _announced.get(entry["target"]) == (tag, kind):
            continue
        _announced[entry["target"]] = (tag, kind)
        if bus is not None:
            bus.publish(
                "image.update",
                {"image": entry["ref"], "latest": tag, "target": entry["target"], "kind": kind},
            )
    return count


def _broadcast_cards(bus: EventBus) -> None:
    """The dashboard rides containers.updated; k8s cards refresh on the
    updates.swept event itself."""
    from app.api.containers import containers_by_node

    with session_scope() as session:
        for node_uuid, containers in containers_by_node(session).items():
            bus.publish("containers.updated", {"uuid": node_uuid, "containers": containers})


async def registry_watch(bus: EventBus) -> None:
    global _backoff_once
    await asyncio.sleep(STARTUP_DELAY_S)
    while True:
        try:
            await sweep_once(bus)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("registry sweep failed")
        wait = INTERVAL_S * 2 if _backoff_once else INTERVAL_S
        _backoff_once = False
        await asyncio.sleep(wait)
