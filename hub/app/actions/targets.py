"""Target strings name what an action operates on:

    docker:<node uuid>:<container name>
    k8s:<cluster id>:<kind>:<namespace>:<name>   kind ∈ deployment|statefulset|daemonset|cronjob|pod
    node:<node uuid>

Names, not ids, so a target survives container recreation."""

from dataclasses import dataclass

from sqlalchemy import select

K8S_KINDS = {"deployment", "statefulset", "daemonset", "cronjob", "pod"}


@dataclass(frozen=True, slots=True)
class DockerTarget:
    node_uuid: str
    name: str


@dataclass(frozen=True, slots=True)
class K8sTarget:
    cluster_id: int
    kind: str
    namespace: str
    name: str


@dataclass(frozen=True, slots=True)
class NodeTarget:
    node_uuid: str


@dataclass(frozen=True, slots=True)
class BatchTarget:
    """`gitops:batch` — one commit for many services (the /updates apply);
    `gitops:file` — a repo file no service owns (the config editor)."""

    name: str = "batch"


GITOPS_TARGETS = {"batch", "file"}


Target = DockerTarget | K8sTarget | NodeTarget | BatchTarget


def parse_target(target: str) -> Target:
    scheme, _, rest = target.partition(":")
    if scheme == "docker":
        node_uuid, sep, name = rest.partition(":")
        if not sep or not node_uuid or not name:
            raise ValueError("docker target must be docker:<node uuid>:<container name>")
        return DockerTarget(node_uuid, name)
    if scheme == "k8s":
        parts = rest.split(":", 3)
        if len(parts) != 4 or not all(parts):
            raise ValueError("k8s target must be k8s:<cluster>:<kind>:<namespace>:<name>")
        cluster, kind, namespace, name = parts
        if not cluster.isdigit():
            raise ValueError("k8s cluster id must be numeric")
        if kind not in K8S_KINDS:
            raise ValueError(f"unknown k8s kind {kind!r}")
        return K8sTarget(int(cluster), kind, namespace, name)
    if scheme == "node":
        if not rest or ":" in rest:
            raise ValueError("node target must be node:<node uuid>")
        return NodeTarget(rest)
    if scheme == "gitops":
        if rest not in GITOPS_TARGETS:
            raise ValueError("gitops target must be gitops:batch or gitops:file")
        return BatchTarget(rest)
    raise ValueError(f"unknown target scheme {scheme!r}")


def target_str(target: Target) -> str:
    if isinstance(target, DockerTarget):
        return f"docker:{target.node_uuid}:{target.name}"
    if isinstance(target, K8sTarget):
        return f"k8s:{target.cluster_id}:{target.kind}:{target.namespace}:{target.name}"
    if isinstance(target, BatchTarget):
        return f"gitops:{target.name}"
    return f"node:{target.node_uuid}"


def label_for(kind: str, target: Target, params: dict | None = None) -> str:
    """Human label for the timeline: 'restart romm', 'update romm → 5.3.1'."""
    params = params or {}
    name = getattr(target, "name", "node")
    if kind in ("host.reboot", "host.shutdown"):
        verb = "reboot" if kind == "host.reboot" else "shut down"
        return f"{verb} {node_name(target.node_uuid) if isinstance(target, NodeTarget) else name}"
    if kind in ("docker.exec", "k8s.exec"):
        return f"shell on {name}"
    if kind == "gitops.file.set":
        return f"edit {params.get('path') or 'file'}"
    if kind == "gitops.update":
        count = len(params.get("items") or [])
        return f"update {count} service{'' if count == 1 else 's'}"
    if kind == "gitops.app.create":
        return f"add {params.get('name') or name}"
    if kind == "gitops.app.remove":
        return f"remove {name}"
    if kind == "k8s.scale":
        return f"scale {name} to {params.get('replicas', '?')}"
    if kind == "k8s.cronjob.suspend":
        return f"{'suspend' if params.get('suspended') else 'resume'} {name}"
    if kind == "gitops.config.set":
        return f"configure {name}"
    if kind == "gitops.secret.set":
        return f"set secrets for {name}"
    if kind == "gitops.image.set":
        tag = str(params.get("image", "")).rsplit(":", 1)[-1] or "?"
        return ("adopt " if params.get("deploy") is False else "update ") + f"{name} → {tag}"
    if kind == "gitops.revert":
        return f"revert {str(params.get('commit', ''))[:7]} on {name}"
    if kind == "compose.deploy":
        return f"deploy {name}"
    if kind == "docker.recreate":
        return f"recreate {name}"
    if kind == "argo.refresh":
        return f"refresh {name}"
    if kind == "argo.sync":
        return f"sync {name}"
    verb = kind.rsplit(".", 1)[-1]
    if isinstance(target, K8sTarget):
        if kind == "k8s.cronjob.run":
            return f"run {target.name} now"
        if kind == "k8s.pod.delete":
            return f"delete pod {target.name}"
        return f"{verb} {target.name}"
    if isinstance(target, DockerTarget):
        return f"{verb} {target.name}"
    return f"{verb} node"


def node_name(node_uuid: str) -> str:
    """The node's display name for a label; the uuid prefix when unknown."""
    from app.db import session_scope
    from app.models import Node

    with session_scope() as session:
        name = session.scalar(select(Node.name).where(Node.uuid == node_uuid))
    return name or node_uuid[:8]
