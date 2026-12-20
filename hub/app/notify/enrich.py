"""Fill in what publishers do not carry, before rendering: the node's name
and last heartbeat from `uuid`, the cluster's name and node from
`cluster_id`. One DB read per event; never overwrites a field the publisher
already set."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import K8sCluster, Node


def _node_uuid(topic: str, data: dict) -> str | None:
    if topic == "k8s.cluster.discovered":
        return data.get("node")
    return data.get("uuid") or data.get("node_uuid")


def enrich(session: Session, topic: str, data: dict) -> dict:
    out = dict(data)
    if topic.startswith("node.") and data.get("name"):
        out.setdefault("node_name", data["name"])
    if topic == "k8s.cluster.discovered":
        out.setdefault("cluster", data.get("name"))
        out.setdefault("cluster_id", data.get("id"))

    uuid = _node_uuid(topic, data)
    if uuid and (not out.get("node_name") or "node_last_seen" not in out):
        node = session.scalar(select(Node).where(Node.uuid == uuid))
        if node is not None:
            out.setdefault("node_name", node.name)
            out.setdefault("node_last_seen", node.last_seen)

    cluster_id = out.get("cluster_id")
    if isinstance(cluster_id, int) and (not out.get("cluster") or "cluster_node" not in out):
        cluster = session.get(K8sCluster, cluster_id)
        if cluster is not None:
            out.setdefault("cluster", cluster.name)
            node = (
                session.get(Node, cluster.discovered_node_id)
                if cluster.discovered_node_id is not None
                else None
            )
            out.setdefault("cluster_node", node.name if node is not None else None)
    return out
