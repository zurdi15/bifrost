"""Live objects vs. Git: fetch a resource from the API server, normalize it
the way `kubectl neat` does, and diff it against the manifest document the
GitOps repo holds. A background sweep keeps a per-card `drifted` flag so the
dashboard can flag drift ArgoCD reports as Synced (defaults aside)."""

import asyncio
import contextlib
import copy
import difflib
import logging
from dataclasses import dataclass

import httpx
import yaml
from sqlalchemy import select

from app.bus import EventBus
from app.db import session_scope
from app.k8s import ops
from app.models import K8sWorkload

logger = logging.getLogger("bifrost.k8s.live")

KIND_PATHS = {
    "deployment": "/apis/apps/v1/namespaces/{ns}/deployments/{name}",
    "statefulset": "/apis/apps/v1/namespaces/{ns}/statefulsets/{name}",
    "daemonset": "/apis/apps/v1/namespaces/{ns}/daemonsets/{name}",
    "cronjob": "/apis/batch/v1/namespaces/{ns}/cronjobs/{name}",
    "job": "/apis/batch/v1/namespaces/{ns}/jobs/{name}",
    "pod": "/api/v1/namespaces/{ns}/pods/{name}",
    "service": "/api/v1/namespaces/{ns}/services/{name}",
    "configmap": "/api/v1/namespaces/{ns}/configmaps/{name}",
    "secret": "/api/v1/namespaces/{ns}/secrets/{name}",
    "ingress": "/apis/networking.k8s.io/v1/namespaces/{ns}/ingresses/{name}",
}
KINDS = set(KIND_PATHS)

# What the API server adds and a manifest never says.
DROPPED_METADATA = {
    "managedFields",
    "uid",
    "resourceVersion",
    "creationTimestamp",
    "generation",
    "selfLink",
}
DROPPED_ANNOTATIONS = {
    "kubectl.kubernetes.io/last-applied-configuration",
    "deployment.kubernetes.io/revision",
    "argocd.argoproj.io/tracking-id",
}
TRACKING_LABELS = {"app.kubernetes.io/instance", "argocd.argoproj.io/instance"}

SWEEP_INTERVAL_S = 600
STARTUP_DELAY_S = 120


@dataclass(frozen=True, slots=True)
class LiveTarget:
    cluster_id: int
    kind: str
    namespace: str
    name: str


def parse_target(target: str) -> LiveTarget:
    """`k8s:<cluster>:<kind>:<ns>:<name>` for any kind the API knows here —
    wider than the action targets, which stop at workloads."""
    parts = target.split(":", 4)
    if len(parts) != 5 or parts[0] != "k8s" or not all(parts):
        raise ValueError("target must be k8s:<cluster>:<kind>:<namespace>:<name>")
    _, cluster, kind, namespace, name = parts
    if not cluster.isdigit():
        raise ValueError("k8s cluster id must be numeric")
    kind = kind.lower()
    if kind not in KINDS:
        raise ValueError(f"unsupported kind {kind!r}")
    return LiveTarget(int(cluster), kind, namespace, name)


async def live_object(cluster_id: int, kind: str, ns: str, name: str) -> dict:
    """The object as the API server holds it; LookupError when it is gone."""
    client = ops.client_for(cluster_id)
    try:
        return await client.get(KIND_PATHS[kind].format(ns=ns, name=name))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise LookupError(f"{kind}/{name} not found in {ns}") from exc
        raise
    finally:
        await client.close()


def _prune(live: object, template: object) -> object:
    """Keep only what the template mentions: keys absent from the manifest
    are defaults the API server filled in, not drift. Lists compare by
    position — a manifest with two containers keeps two."""
    if isinstance(live, dict) and isinstance(template, dict):
        return {k: _prune(v, template[k]) for k, v in live.items() if k in template}
    if isinstance(live, list) and isinstance(template, list):
        return [
            _prune(item, template[i]) if i < len(template) else item for i, item in enumerate(live)
        ]
    return live


def neat(obj: dict, template: dict | None = None) -> dict:
    out = copy.deepcopy(obj)
    out.pop("status", None)
    metadata = out.get("metadata") or {}
    for key in DROPPED_METADATA:
        metadata.pop(key, None)
    annotations = metadata.get("annotations") or {}
    for key in DROPPED_ANNOTATIONS:
        annotations.pop(key, None)
    if not annotations:
        metadata.pop("annotations", None)
    labels = metadata.get("labels") or {}
    if template is not None:
        template_labels = (template.get("metadata") or {}).get("labels") or {}
        for key in TRACKING_LABELS:
            if key not in template_labels:
                labels.pop(key, None)
    if not labels:
        metadata.pop("labels", None)
    if str(out.get("kind", "")).lower() == "secret":
        for section in ("data", "stringData"):
            values = out.get(section)
            if isinstance(values, dict):
                out[section] = dict.fromkeys(values, "***")
    if template is not None:
        out = _prune(out, template)
    return out


def to_yaml(obj: dict) -> str:
    return yaml.safe_dump(obj, sort_keys=False, default_flow_style=False, allow_unicode=True)


def _sorted_yaml(obj: dict) -> str:
    """Key-sorted dump for diffing: the API server and the manifest never
    agree on key order, and order is not drift."""
    return yaml.safe_dump(obj, sort_keys=True, default_flow_style=False, allow_unicode=True)


def git_doc(text: str, kind: str, namespace: str, name: str) -> tuple[int, dict] | None:
    """(index, document) of the manifest for kind+name in a multi-doc file;
    the one naming the namespace wins when several match."""
    found: list[tuple[int, dict]] = []
    for index, doc in enumerate(yaml.safe_load_all(text)):
        if not isinstance(doc, dict):
            continue
        meta = doc.get("metadata") or {}
        if str(doc.get("kind", "")).lower() == kind and meta.get("name") == name:
            found.append((index, doc))
    if not found:
        return None
    for index, doc in found:
        if (doc.get("metadata") or {}).get("namespace") == namespace:
            return index, doc
    return found[0]


async def diff_for(target: LiveTarget) -> dict:
    """{file, doc, live_yaml, git_yaml, diff, drifted} — LookupError when the
    target has no Git location or no live object, PermissionError without a
    repo."""
    from app.gitops import worker as gitops

    facade = gitops.current
    if facade is None or facade.mapper is None or facade.repo is None:
        raise PermissionError("no GitOps repo configured (BIFROST_GITOPS_REPO)")
    location = facade.mapper.k8s(
        target.kind, target.namespace, target.name, gitops.argo_rows(target.cluster_id)
    )
    if location is None or not location.get("file"):
        raise LookupError(f"{target.kind}/{target.name} has no manifest in the repo")
    picked = git_doc(facade.repo.read(location["file"]), target.kind, target.namespace, target.name)
    if picked is None:
        raise LookupError(f"{location['file']} holds no {target.kind}/{target.name}")
    index, manifest = picked
    live = await live_object(target.cluster_id, target.kind, target.namespace, target.name)
    pruned = neat(live, template=manifest)
    # Structural comparison: dict order differs between the API server and
    # the file, and that is not drift. The diff text is built from key-sorted
    # dumps for the same reason; the viewers keep the natural order.
    drifted = pruned != manifest
    diff = ""
    if drifted:
        diff = "".join(
            difflib.unified_diff(
                _sorted_yaml(manifest).splitlines(keepends=True),
                _sorted_yaml(pruned).splitlines(keepends=True),
                fromfile=f"a/{location['file']}",
                tofile="b/live",
            )
        )
    return {
        "file": location["file"],
        "doc": index,
        "live_yaml": to_yaml(pruned),
        "git_yaml": to_yaml(manifest),
        "diff": diff,
        "drifted": drifted,
    }


# ── drift sweep ──────────────────────────────────────────────────────────────

# card id → drifted, from the last sweep; missing = never evaluated.
_drifted: dict[str, bool] = {}


def drifted_for(card_id: str) -> bool | None:
    return _drifted.get(card_id)


def _workload_targets() -> list[tuple[str, LiveTarget]]:
    with session_scope() as session:
        rows = session.scalars(
            select(K8sWorkload).where(
                K8sWorkload.kind.in_(["deployment", "statefulset", "daemonset"])
            )
        ).all()
        return [
            (
                f"k8s:{w.cluster_id}:{w.kind}:{w.namespace}:{w.name}",
                LiveTarget(w.cluster_id, w.kind, w.namespace, w.name),
            )
            for w in rows
        ]


async def sweep_once(bus: EventBus | None = None) -> dict[str, bool]:
    """Recompute `drifted` for every workload with a Git location; announce
    changed clusters so the cards refresh."""
    from app.gitops import worker as gitops

    if gitops.current is None or not gitops.current.configured:
        if _drifted:
            _drifted.clear()
        return {}
    fresh: dict[str, bool] = {}
    changed_clusters: set[int] = set()
    for card_id, target in _workload_targets():
        try:
            fresh[card_id] = (await diff_for(target))["drifted"]
        except (LookupError, PermissionError):
            continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — one unreachable cluster must not stop the sweep
            logger.debug("drift check failed for %s: %s", card_id, exc)
            continue
        if _drifted.get(card_id) != fresh[card_id]:
            changed_clusters.add(target.cluster_id)
    for card_id in set(_drifted) - set(fresh):
        changed_clusters.add(int(card_id.split(":", 2)[1]))
    _drifted.clear()
    _drifted.update(fresh)
    if bus is not None:
        for cluster_id in sorted(changed_clusters):
            bus.publish("k8s.drift.updated", {"cluster_id": cluster_id})
    return dict(fresh)


async def drift_watch(bus: EventBus) -> None:
    await asyncio.sleep(STARTUP_DELAY_S)
    while True:
        with contextlib.suppress(Exception):
            await sweep_once(bus)
        await asyncio.sleep(SWEEP_INTERVAL_S)
