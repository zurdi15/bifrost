"""Docker deploys: an image change on a running container, per (node,
container *name*) — names survive recreation, container ids do not.

Called in the same session as apply_containers_full; returns the
`deploy.finished` payloads to publish once the session is committed.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ingest import protocol as proto
from app.models import ContainerImage, now_ts


def is_hub_image(image: str) -> bool:
    """Bifrost's own hub image, whatever registry it is pulled from. Hidden
    containers (bifrost.hide) still count: the agent is hidden and its
    roll-outs are deploys too."""
    repo = image.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]
    return repo == "bifrost-hub"


def _tag(image: str) -> str | None:
    last = image.split("@", 1)[0].rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[1] if ":" in last else None


def track(
    session: Session,
    node_id: int,
    node_uuid: str,
    node_name: str,
    containers: list[proto.ContainerInfo],
) -> list[dict]:
    rows = {
        r.name: r
        for r in session.scalars(select(ContainerImage).where(ContainerImage.node_id == node_id))
    }
    changes: list[dict] = []
    ts = now_ts()
    for info in containers:
        if info.state != "running" or not info.image:
            continue
        if is_hub_image(info.image):
            continue  # the hub announces itself through hub.upgraded
        digest = info.image_digest or None
        row = rows.get(info.name)
        if row is None:
            row = ContainerImage(
                node_id=node_id,
                name=info.name,
                image=info.image,
                image_digest=digest,
                updated_at=ts,
            )
            session.add(row)
            rows[info.name] = row
            continue  # first sight: nothing to compare with
        changed = row.image != info.image
        digest_only = not changed and bool(
            row.image_digest and digest and row.image_digest != digest
        )
        if changed or digest_only:
            compose = info.compose
            changes.append(
                {
                    "source": "docker",
                    "uuid": node_uuid,
                    "node_name": node_name,
                    "name": info.name,
                    "project": (compose.project if compose and compose.project else info.name),
                    "from_image": row.image,
                    "to_image": info.image,
                    "version": _tag(info.image),
                    "digest_only": digest_only,
                }
            )
        if changed or digest_only or (digest and row.image_digest != digest):
            row.image = info.image
            row.image_digest = digest
            row.updated_at = ts
    return changes
