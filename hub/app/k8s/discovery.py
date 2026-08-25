"""Auto-registration of clusters reported by agents via k8s_detected."""

import json
import logging
import socket

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ingest import protocol as proto
from app.k8s.client import K8sAuthError, parse_kubeconfig, rewrite_localhost
from app.models import K8sCluster, Node

logger = logging.getLogger("bifrost.k8s")


def resolve_node_name(node_name: str) -> str | None:
    """The node's name as seen from the hub, or None when it does not resolve
    (or resolves to loopback — a hosts-file artifact, never a route)."""
    try:
        addr = socket.gethostbyname(node_name)
    except OSError:
        return None
    return None if addr.startswith("127.") else addr


def api_candidates(
    node_name: str, peer_address: str, reported: list[str] | None = None
) -> list[str]:
    """Addresses a discovered API server may answer on, best first.

    The resolved node name goes first: a DNS/MagicDNS route survives address
    changes. Then the host IPs the agent reported from its own network
    namespace. The WebSocket peer address comes last — when the hub's
    published port goes through Docker's userland proxy it is the hub's own
    bridge gateway, which nothing outside that bridge can reach."""
    out: list[str] = []
    for addr in (resolve_node_name(node_name), *(reported or []), peer_address):
        if addr and not addr.startswith("127.") and addr not in out:
            out.append(addr)
    return out


def node_api_address(
    node_name: str, peer_address: str, reported: list[str] | None = None
) -> str:
    """Address to substitute for a localhost API server URL: the best of
    api_candidates(), the peer address when there is nothing better."""
    candidates = api_candidates(node_name, peer_address, reported)
    return candidates[0] if candidates else peer_address


def register_discovered_cluster(
    session: Session, node: Node, msg: proto.K8sDetected, node_address: str
) -> tuple[K8sCluster, bool]:
    """Create or refresh the cluster detected on a node. Returns (row, created).

    With a readable kubeconfig the cluster is immediately operational: a
    localhost API server URL is rewritten to the address the agent connected
    from. Without one, the row waits for credentials from the UI."""
    name = f"{msg.distro or 'k8s'}@{node.name}"
    candidates = api_candidates(node.name, node_address, msg.addresses)
    node_address = candidates[0] if candidates else node_address
    cluster = session.scalar(
        select(K8sCluster).where(
            K8sCluster.source == "discovered", K8sCluster.discovered_node_id == node.id
        )
    )
    created = cluster is None
    if cluster is None:
        cluster = K8sCluster(
            name=name, source="discovered", discovered_node_id=node.id, enabled=True
        )
        session.add(cluster)
    else:
        # Discovered names follow the node (it may have healed from a
        # container-id hostname to the real one since first contact).
        cluster.name = name

    api_url = msg.api_endpoint
    if msg.kubeconfig:
        try:
            parsed = parse_kubeconfig(msg.kubeconfig)
            api_url = rewrite_localhost(parsed["server"] or api_url, node_address)
            cluster.kubeconfig_content = msg.kubeconfig
            cluster.auth_mode = "kubeconfig"
            cluster.status = cluster.status or "discovered"
        except K8sAuthError as exc:
            logger.warning("discovered kubeconfig from %s unparseable: %s", node.name, exc)
    if api_url:
        cluster.api_url = rewrite_localhost(api_url, node_address)
    cluster.api_candidates_json = json.dumps(candidates)
    session.flush()
    return cluster, created
