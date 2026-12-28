import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.ingest import protocol as proto
from app.models import Container, Disk, FsMount, ServiceOverride, now_ts

BIFROST_LABEL_PREFIX = "bifrost."
META_KEYS = ("name", "icon", "url", "group", "hide", "port", "expose", "path")
BOOL_KEYS = ("hide", "expose")


def extract_bifrost_meta(labels: dict[str, str]) -> dict:
    """bifrost.* labels → widget metadata. `hide`/`expose` are boolean, rest
    are strings."""
    meta: dict = {}
    for key in META_KEYS:
        value = labels.get(BIFROST_LABEL_PREFIX + key)
        if value is None:
            continue
        meta[key] = value.lower() in ("true", "1", "yes") if key in BOOL_KEYS else value
    return meta


def is_supervised(labels: dict[str, str]) -> bool:
    """Run by Home Assistant's Supervisor, which owns its lifecycle and its
    updates. A Home Assistant installed as a plain container is not."""
    return "supervisor_managed" in labels or labels.get("io.hass.type") == "supervisor"


def container_meta(labels: dict[str, str]) -> dict:
    """The bifrost.* labels of a container. A supervised one is a part of its
    machine, not a service: off the dashboard and without a route, unless its
    labels say otherwise (an override from the UI still wins)."""
    meta = extract_bifrost_meta(labels)
    if is_supervised(labels):
        meta = {"hide": True, "expose": False, **meta}
    return meta


def published_tcp_ports(ports: list[str]) -> list[int]:
    """Distinct host-published TCP ports: "8085:8080/tcp" → 8085. Tolerates a
    bind address prefix ("0.0.0.0:8085:8080"); "2019/tcp" alone is unpublished."""
    out: list[int] = []
    for entry in ports:
        spec, _, proto = entry.partition("/")
        if proto not in ("", "tcp"):
            continue
        parts = spec.split(":")
        if len(parts) >= 2 and parts[-2].isdigit() and int(parts[-2]) not in out:
            out.append(int(parts[-2]))
    return out


def routable_tcp_ports(ports: list[str], network_mode: str | None) -> list[int]:
    """Ports a gateway can dial. Normally the host-published mappings; for
    host-network containers the EXPOSE'd ports — the app listens on the host
    directly, so "4096/tcp" IS reachable there (and only there)."""
    if network_mode != "host":
        return published_tcp_ports(ports)
    out: list[int] = []
    for entry in ports:
        spec, _, proto = entry.partition("/")
        if proto not in ("", "tcp"):
            continue
        parts = spec.split(":")
        cand = parts[0] if len(parts) == 1 else parts[-2]
        if cand.isdigit() and int(cand) not in out:
            out.append(int(cand))
    return out


def derive_url(container: Container, meta: dict, domain: str) -> str | None:
    """Convention URL for label-less services: https://<name>.<domain>.

    Only when unambiguous — the container can opt out with
    bifrost.expose=false, and it needs bifrost.port or exactly one routable
    TCP port; routing to "one of several" would be a guess."""
    if not domain or meta.get("url") or meta.get("expose") is False:
        return None
    if not meta.get("port"):
        ports = routable_tcp_ports(json.loads(container.ports_json or "[]"), container.network_mode)
        if len(ports) != 1:
            return None
    path = meta.get("path") or ""
    if path and not path.startswith("/"):
        path = "/" + path
    return f"https://{container.name}.{domain}{path}"


def collapse_override(values: dict, label_meta: dict) -> dict:
    """Drop override fields that just repeat the label-derived meta.

    Storing them would pin the value forever: the row silently beats any later
    label change (e.g. un-hiding in the UI left a sticky hide=false that made
    a subsequent bifrost.hide=true label a no-op)."""
    for field, value in values.items():
        if value is None:
            continue
        key = "group" if field == "group_name" else field
        inherited = label_meta.get(key, False) if key == "hide" else label_meta.get(key)
        if value == inherited:
            values[field] = None
    return values


def merge_override(meta: dict, override: ServiceOverride | None) -> dict:
    """UI-set overrides win over bifrost.* label meta; NULL fields inherit."""
    if override is None:
        return meta
    for key, value in (
        ("name", override.name),
        ("icon", override.icon),
        ("url", override.url),
        ("group", override.group_name),
    ):
        if value:
            meta[key] = value
    if override.hide is not None:
        meta["hide"] = override.hide
    return meta


def overrides_for_node(session: Session, node_id: int) -> dict[str, ServiceOverride]:
    return {
        o.container_name: o
        for o in session.scalars(select(ServiceOverride).where(ServiceOverride.node_id == node_id))
    }


def serialize_container(
    container: Container,
    node_uuid: str,
    node_name: str,
    override: ServiceOverride | None = None,
) -> dict:
    from app import registry
    from app.gitops import worker as gitops

    label_meta = json.loads(container.bifrost_meta_json or "{}")
    meta = merge_override(dict(label_meta), override)
    derived = derive_url(container, meta, settings.service_domain)
    if derived:
        meta["url"] = derived
    compose = json.loads(container.compose_json) if container.compose_json else None
    supervised = is_supervised(json.loads(container.labels_json or "{}"))
    update, update_kind = (
        (None, None)
        if supervised
        else registry.latest_for(
            container.image or "", f"docker:{node_uuid}:{container.name}", container.image_digest
        )
    )
    return {
        "supervised": supervised,
        "update": update,
        "update_kind": update_kind,
        "image_digest": container.image_digest,
        # compose / clone / git / drift: where this container comes from in
        # the GitOps repo and whether the host runs what the repo says.
        **gitops.docker_card_fields(compose, container.image or "", node_uuid),
        "id": container.container_id,
        "name": container.name,
        "image": container.image,
        "state": container.state,
        "health": container.health,
        "ports": json.loads(container.ports_json or "[]"),
        "meta": meta,
        # What the bifrost.* labels say, so the UI can tell inherited values
        # (which an empty override field falls back to) from custom ones.
        "label_meta": label_meta,
        "started_at": container.started_at,
        "cpu_pct": container.cpu_pct,
        "mem_pct": container.mem_pct,
        "mem_bytes": container.mem_bytes,
        "updated_at": container.updated_at,
        "node_uuid": node_uuid,
        "node_name": node_name,
        "source": "docker",
    }


def apply_containers_full(
    session: Session, node_id: int, containers: list[proto.ContainerInfo]
) -> None:
    """Reconcile the node's container set: upsert reported, delete vanished."""
    existing = {
        c.container_id: c
        for c in session.scalars(select(Container).where(Container.node_id == node_id))
    }
    seen: set[str] = set()
    ts = now_ts()
    for info in containers:
        seen.add(info.container_id)
        row = existing.get(info.container_id)
        if row is None:
            row = Container(node_id=node_id, container_id=info.container_id, name=info.name)
            session.add(row)
        row.name = info.name
        row.image = info.image
        row.state = info.state
        row.health = info.health
        row.ports_json = json.dumps(info.ports)
        row.labels_json = json.dumps(info.labels)
        row.network_mode = info.network_mode or None
        row.bifrost_meta_json = json.dumps(container_meta(info.labels))
        row.compose_json = json.dumps(info.compose.model_dump()) if info.compose else None
        row.image_digest = info.image_digest or None
        row.started_at = info.started_at
        row.updated_at = ts
    for container_id, row in existing.items():
        if container_id not in seen:
            session.delete(row)


def apply_container_stats(session: Session, node_id: int, stats: list[proto.ContainerStat]) -> None:
    """Update live cpu/mem on known containers; unknown ids are ignored
    (stats can race the next containers_full after a recreate)."""
    rows = {
        c.container_id: c
        for c in session.scalars(select(Container).where(Container.node_id == node_id))
    }
    for stat in stats:
        row = rows.get(stat.container_id)
        if row is None:
            continue
        row.cpu_pct = stat.cpu_pct
        row.mem_pct = stat.mem_pct
        row.mem_bytes = stat.mem_bytes


def list_node_containers(
    session: Session, node_id: int, node_uuid: str, node_name: str
) -> list[dict]:
    rows = session.scalars(
        select(Container).where(Container.node_id == node_id).order_by(Container.name)
    ).all()
    overrides = overrides_for_node(session, node_id)
    return [serialize_container(c, node_uuid, node_name, overrides.get(c.name)) for c in rows]


def serialize_mount(mount: FsMount) -> dict:
    used_pct = None
    if mount.total_bytes:
        used_pct = round((mount.used_bytes or 0) * 100 / mount.total_bytes, 2)
    return {
        "mountpoint": mount.mountpoint,
        "device": mount.device,
        "fstype": mount.fstype,
        "total_bytes": mount.total_bytes,
        "used_bytes": mount.used_bytes,
        "used_pct": used_pct,
        "stale": mount.stale,
        "updated_at": mount.updated_at,
    }


def serialize_disk(disk: Disk, node_uuid: str = "", node_name: str = "") -> dict:
    return {
        "device": disk.device,
        "model": disk.model,
        "serial": disk.serial,
        "kind": disk.kind,
        "capacity_bytes": disk.capacity_bytes,
        "smart_status": disk.smart_status,
        "temp_c": disk.temp_c,
        "power_on_hours": disk.power_on_hours,
        "realloc_sectors": disk.realloc_sectors,
        "pending_sectors": disk.pending_sectors,
        "wear_pct": disk.wear_pct,
        "updated_at": disk.updated_at,
        "node_uuid": node_uuid,
        "node_name": node_name,
    }


def apply_smart(session: Session, node_id: int, disks: list[proto.SmartDisk]) -> list[Disk]:
    """Upsert the node's disk set by serial; returns current rows."""
    existing = {d.serial: d for d in session.scalars(select(Disk).where(Disk.node_id == node_id))}
    seen: set[str] = set()
    ts = now_ts()
    for info in disks:
        serial = info.serial or info.device  # some USB bridges hide serials
        seen.add(serial)
        row = existing.get(serial)
        if row is None:
            row = Disk(node_id=node_id, serial=serial, device=info.device)
            session.add(row)
        row.device = info.device
        row.model = info.model
        row.kind = info.kind
        row.capacity_bytes = info.capacity_bytes
        row.smart_status = info.smart_status
        row.temp_c = info.temp_c
        row.power_on_hours = info.power_on_hours
        row.realloc_sectors = info.realloc_sectors
        row.pending_sectors = info.pending_sectors
        row.wear_pct = info.wear_pct
        row.smart_json = info.raw_json
        row.updated_at = ts
    for serial, row in existing.items():
        if serial not in seen:
            session.delete(row)
    session.flush()
    return list(session.scalars(select(Disk).where(Disk.node_id == node_id).order_by(Disk.device)))


# Mount points that disappeared, per node: their return is a recovery (F21).
# In memory: after a hub restart a lost mount that comes back is just new.
_lost_mounts: dict[int, set[str]] = {}


def apply_fs(
    session: Session,
    node_id: int,
    mounts: list[proto.FsMountInfo],
    events: list[tuple[str, dict]] | None = None,
) -> list[dict]:
    """Reconcile the node's mount snapshot; returns the serialized list.

    `events` collects what changed for the bus (F21): fs.mount.lost when a
    mount point disappears, fs.mount.stale / fs.mount.recovered when its
    stale flag flips, and .recovered when a lost one comes back."""
    existing = {
        m.mountpoint: m for m in session.scalars(select(FsMount).where(FsMount.node_id == node_id))
    }
    lost = _lost_mounts.setdefault(node_id, set())
    out = events if events is not None else []
    seen: set[str] = set()
    ts = now_ts()
    for info in mounts:
        seen.add(info.mountpoint)
        row = existing.get(info.mountpoint)
        about = {"mountpoint": info.mountpoint, "device": info.device, "fstype": info.fstype}
        if row is None:
            row = FsMount(node_id=node_id, mountpoint=info.mountpoint)
            session.add(row)
            if info.mountpoint in lost:
                lost.discard(info.mountpoint)
                out.append(("fs.mount.recovered", {**about, "was": "lost"}))
            elif info.stale:
                out.append(("fs.mount.stale", about))
        elif bool(row.stale) != bool(info.stale):
            out.append(
                ("fs.mount.stale", about)
                if info.stale
                else ("fs.mount.recovered", {**about, "was": "stale"})
            )
        row.device = info.device
        row.fstype = info.fstype
        row.total_bytes = info.total_bytes
        row.used_bytes = info.used_bytes
        row.stale = info.stale
        row.updated_at = ts
    for mountpoint, row in existing.items():
        if mountpoint not in seen:
            lost.add(mountpoint)
            out.append(
                (
                    "fs.mount.lost",
                    {"mountpoint": mountpoint, "device": row.device, "fstype": row.fstype},
                )
            )
            session.delete(row)
    session.flush()
    rows = session.scalars(
        select(FsMount).where(FsMount.node_id == node_id).order_by(FsMount.mountpoint)
    ).all()
    return [serialize_mount(m) for m in rows]
