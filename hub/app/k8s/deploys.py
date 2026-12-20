"""Deploys and failing workloads, detected hub-side from the inventory sync
(docs/notifications.md, F16 › Deploy detection).

Both trackers are pure and in-memory: the watcher hands them plain dicts of
the state before and after a sync and publishes what they return. A deploy is
an ArgoCD *sync operation* — not a revision change, which in a mono-repo
moves every Application on every commit.
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select

from app.db import session_scope
from app.k8s import mapper
from app.models import Action, GitopsCommit

logger = logging.getLogger("bifrost.deploys")

DEPLOY_TIMEOUT_S = 600
DEPLOY_STALE_S = 900
DEGRADED_SYNCS = 3
TERMINAL_PHASES = ("Succeeded", "Failed", "Error")
FAILED_PHASES = ("Failed", "Error")
WORKLOAD_KINDS = {
    "Deployment": "deployment",
    "StatefulSet": "statefulset",
    "DaemonSet": "daemonset",
}
FAILING_REASONS = frozenset(
    {
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "OOMKilled",
        "CreateContainerConfigError",
        "Error",
    }
)
FAILING_SYNCS = 2
COMMIT_SUBJECT_TIMEOUT_S = 2.0

Resource = tuple[str, str, str]  # (kind, namespace, name), kind lower-case
Images = dict[Resource, list[str]]


def parse_ts(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


@dataclass(frozen=True)
class ArgoState:
    name: str
    namespace: str | None
    sync: str | None
    health: str | None
    revision: str | None
    op_phase: str | None
    op_message: str | None
    op_started: str | None
    op_finished: str | None
    op_revision: str | None
    resources: tuple[Resource, ...]

    @classmethod
    def of(cls, row: dict) -> "ArgoState":
        """From a mapped k8s_argo_apps row (dict) — before or after a sync."""
        try:
            operation = json.loads(row.get("operation_json") or "{}") or {}
        except ValueError:
            operation = {}
        try:
            resources = json.loads(row.get("resources_json") or "[]") or []
        except ValueError:
            resources = []
        return cls(
            name=row.get("name") or "",
            namespace=row.get("namespace"),
            sync=row.get("sync_status"),
            health=row.get("health_status"),
            revision=row.get("revision"),
            op_phase=operation.get("phase"),
            op_message=operation.get("message"),
            op_started=operation.get("started_at"),
            op_finished=operation.get("finished_at"),
            op_revision=operation.get("revision"),
            resources=tuple(
                (r.get("kind", ""), r.get("namespace", ""), r.get("name", ""))
                for r in resources
                if isinstance(r, dict)
            ),
        )


def trim_resources(status: dict) -> list[dict]:
    """status.resources → the workloads an Application owns."""
    out = []
    for r in status.get("resources") or []:
        kind = WORKLOAD_KINDS.get(r.get("kind", ""))
        if kind is None:
            continue
        out.append({"kind": kind, "namespace": r.get("namespace") or "", "name": r.get("name", "")})
    return out


def images_of(workloads: list[dict]) -> Images:
    out: Images = {}
    for w in workloads:
        try:
            images = json.loads(w.get("images_json") or "[]") or []
        except ValueError:
            images = []
        out[(w["kind"], w["namespace"], w["name"])] = [str(i) for i in images]
    return out


def workload_reasons(pods: list[dict]) -> dict[Resource, tuple[str | None, int]]:
    """(kind, ns, name) → (first failing reason among its pods, restarts)."""
    out: dict[Resource, tuple[str | None, int]] = {}
    for pod in pods:
        owner = mapper.workload_of_pod(pod)
        if owner is None:
            continue
        states = pod.get("container_states")
        if states is None:
            try:
                states = json.loads(pod.get("container_states_json") or "[]")
            except ValueError:
                states = []
        reason = mapper.pod_reason(states)
        reason = reason if reason in FAILING_REASONS else None
        prev_reason, prev_restarts = out.get(owner, (None, 0))
        out[owner] = (prev_reason or reason, prev_restarts + int(pod.get("restarts") or 0))
    return out


def _tag_of(image: str | None) -> str | None:
    if not image:
        return None
    last = image.split("@", 1)[0].rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[1] if ":" in last else None


def diff_images(
    resources: tuple[Resource, ...], before: Images | None, after: Images
) -> list[dict]:
    changes = []
    for resource in resources:
        now = after.get(resource)
        if now is None:
            continue
        was = (before or {}).get(resource, [])
        for i, image in enumerate(now):
            previous = was[i] if i < len(was) else None
            if before is not None and previous == image:
                continue
            kind, namespace, name = resource
            changes.append(
                {
                    "kind": kind,
                    "namespace": namespace,
                    "workload": name,
                    "from": previous,
                    "to": image,
                }
            )
    return changes


@dataclass
class Pending:
    op_started: str | None
    from_revision: str | None
    to_revision: str | None
    images_before: Images | None  # None: unknown (hub restarted mid-deploy)
    started: int  # when the operation started (duration)
    observed: int  # when the hub first saw it (timeout)
    degraded: int = 0
    announced_start: bool = False


@dataclass
class DeployTracker:
    timeout_s: int = DEPLOY_TIMEOUT_S
    stale_s: int = DEPLOY_STALE_S
    pending: dict[tuple[int, str], Pending] = field(default_factory=dict)

    def observe(
        self,
        cluster_id: int,
        argo_before: dict[str, ArgoState],
        argo_after: dict[str, ArgoState],
        images_before: Images,
        images_after: Images,
        now: int,
        reasons: dict[Resource, tuple[str | None, int]] | None = None,
    ) -> list[tuple[str, dict]]:
        events: list[tuple[str, dict]] = []

        for name, after in argo_after.items():
            key = (cluster_id, name)
            before = argo_before.get(name)
            if before is None:
                # Priming: a new app's operationState is history, not news —
                # unless it is still running.
                if after.op_phase == "Running" and key not in self.pending:
                    self.pending[key] = self._new(after, None, images_before, now)
                continue
            new_op = bool(after.op_started) and after.op_started != before.op_started
            restart_edge = (
                not new_op
                and key not in self.pending
                and before.op_phase == "Running"
                and after.op_phase in TERMINAL_PHASES
                and after.op_started == before.op_started
            )
            if new_op:
                existing = self.pending.get(key)
                if existing is not None:
                    existing.to_revision = after.op_revision or after.revision
                    existing.op_started = after.op_started
                else:
                    self.pending[key] = self._new(after, before, images_before, now)
            elif restart_edge:
                pending = self._new(after, before, images_before, now)
                pending.images_before = None
                self.pending[key] = pending

        for key in list(self.pending):
            cid, name = key
            if cid != cluster_id:
                continue
            pending = self.pending[key]
            after = argo_after.get(name)
            if after is None:
                del self.pending[key]  # app gone: drop silently
                continue
            event = self._evaluate(cluster_id, after, pending, images_after, now, reasons or {})
            if event is not None:
                del self.pending[key]
                events.append(event)
            elif not pending.announced_start:
                pending.announced_start = True
                events.append(("deploy.started", self._payload(cluster_id, after, pending, now)))
        return events

    def _new(
        self, after: ArgoState, before: ArgoState | None, images_before: Images, now: int
    ) -> Pending:
        return Pending(
            op_started=after.op_started,
            from_revision=(before.op_revision or before.revision) if before else None,
            to_revision=after.op_revision or after.revision,
            images_before={r: images_before[r] for r in after.resources if r in images_before},
            started=parse_ts(after.op_started) or now,
            observed=now,
        )

    def _payload(self, cluster_id: int, after: ArgoState, pending: Pending, now: int) -> dict:
        namespace = after.resources[0][1] if after.resources else None
        return {
            "source": "k8s",
            "cluster_id": cluster_id,
            "app": after.name,
            "namespace": namespace,
            "from_revision": pending.from_revision,
            "to_revision": pending.to_revision or after.op_revision or after.revision,
            "sync": after.sync,
            "health": after.health,
            "stale": False,
        }

    def _evaluate(
        self,
        cluster_id: int,
        after: ArgoState,
        pending: Pending,
        images_after: Images,
        now: int,
        reasons: dict[Resource, tuple[str | None, int]],
    ) -> tuple[str, dict] | None:
        data = self._payload(cluster_id, after, pending, now)
        finished = parse_ts(after.op_finished)
        data["duration_s"] = max(0, (finished or now) - pending.started)
        changes = diff_images(after.resources, pending.images_before, images_after)
        new_tags = {t for c in changes if (t := _tag_of(c["to"]))}
        data["images"] = changes
        data["version"] = next(iter(new_tags)) if len(new_tags) == 1 else None
        if pending.images_before is None:
            data["images_before_unknown"] = True
        data["reason"] = None
        data["rollback"] = None
        data["stale"] = bool(finished and now - finished > self.stale_s)

        if after.op_phase in FAILED_PHASES:
            data["reason"] = after.op_message or after.op_phase
            return "deploy.failed", data
        if after.op_phase == "Succeeded" and after.health == "Healthy":
            return ("deploy.finished" if changes else "deploy.synced"), data
        if after.health == "Degraded":
            pending.degraded += 1
            if pending.degraded >= DEGRADED_SYNCS:
                pod_reasons = sorted(
                    {reasons[r][0] for r in after.resources if reasons.get(r, (None, 0))[0]}
                )
                data["reason"] = "Degraded" + (f": {', '.join(pod_reasons)}" if pod_reasons else "")
                return "deploy.failed", data
        else:
            pending.degraded = 0
        if now - pending.observed > self.timeout_s:
            data["timeout_min"] = self.timeout_s // 60
            data["reason"] = None
            return "deploy.failed", data
        return None


# ── failing workloads ────────────────────────────────────────────────────────


@dataclass
class _Health:
    candidate: str | None = None
    count: int = 0
    failing: bool = False


@dataclass
class WorkloadHealthTracker:
    state: dict[int, dict[str, _Health]] = field(default_factory=dict)

    def observe(
        self,
        cluster_id: int,
        workloads: list[dict],
        reasons: dict[Resource, tuple[str | None, int]],
    ) -> list[tuple[str, dict]]:
        priming = cluster_id not in self.state
        known = self.state.setdefault(cluster_id, {})
        seen: set[str] = set()
        events: list[tuple[str, dict]] = []
        for w in workloads:
            kind, namespace, name = w["kind"], w["namespace"], w["name"]
            card_id = f"k8s:{cluster_id}:{kind}:{namespace}:{name}"
            seen.add(card_id)
            reason, restarts = reasons.get((kind, namespace, name), (None, 0))
            entry = known.setdefault(card_id, _Health())
            try:
                images = json.loads(w.get("images_json") or "[]") or []
            except ValueError:
                images = []
            payload = {
                "cluster_id": cluster_id,
                "card_id": card_id,
                "kind": kind,
                "namespace": namespace,
                "workload": name,
                "reason": reason,
                "restarts": restarts,
                "image": images[0] if images else None,
            }
            if priming:
                entry.failing = reason is not None
                entry.candidate, entry.count = reason, 1 if reason else 0
                continue
            if reason is not None:
                entry.count = entry.count + 1 if entry.candidate == reason else 1
                entry.candidate = reason
                if not entry.failing and entry.count >= FAILING_SYNCS:
                    entry.failing = True
                    events.append(("k8s.workload.failing", payload))
                continue
            entry.candidate, entry.count = None, 0
            desired = w.get("replicas_desired")
            ready = w.get("replicas_ready") or 0
            if entry.failing and (not desired or ready >= desired):
                entry.failing = False
                events.append(("k8s.workload.recovered", payload))
        for gone in set(known) - seen:
            del known[gone]
        return events


# ── who and why: annotate deploy events after the fact ──────────────────────


def _commit_rows(shas: set[str]) -> dict[str, tuple[GitopsCommit, Action | None]]:
    if not shas:
        return {}
    with session_scope() as session:
        out = {}
        for commit in session.scalars(select(GitopsCommit).where(GitopsCommit.sha.in_(shas))):
            action = session.get(Action, commit.action_id) if commit.action_id else None
            out[commit.sha] = (commit, action)
        session.expunge_all()
        return out


async def _git_subject(sha: str) -> str | None:
    from app.gitops import worker as gitops_worker

    current = gitops_worker.current
    repo = current.repo if current is not None else None
    if repo is None or not (repo.path / ".git").is_dir():
        return None
    try:
        info = await asyncio.wait_for(repo.show(sha), COMMIT_SUBJECT_TIMEOUT_S)
    except (TimeoutError, Exception):  # noqa: BLE001 — best effort
        return None
    return info.get("message") if info else None


async def annotate(events: list[tuple[str, dict]]) -> None:
    """Fill commit_subject, action_id, requested_by and rollback from the
    hub's own commits; else the subject from the GitOps clone."""
    from app.actions.runner import requested_by_of

    deploys = [d for topic, d in events if topic.startswith("deploy.") and d.get("to_revision")]
    if not deploys:
        return
    rows = await asyncio.to_thread(_commit_rows, {d["to_revision"] for d in deploys})
    subjects: dict[str, str | None] = {}
    for topic, data in events:
        if not topic.startswith("deploy.") or not data.get("to_revision"):
            continue
        sha = data["to_revision"]
        data.setdefault("action_id", None)
        data.setdefault("requested_by", None)
        found = rows.get(sha)
        if found is not None:
            commit, action = found
            data["commit_subject"] = commit.message.splitlines()[0] if commit.message else None
            data["action_id"] = commit.action_id
            data["requested_by"] = requested_by_of(action.params_json) if action else None
            if topic == "deploy.failed":
                data["rollback"] = {
                    "kind": "gitops.revert",
                    "target": commit.target,
                    "params": {"commit": sha},
                }
            continue
        if sha not in subjects:
            subjects[sha] = await _git_subject(sha)
        data["commit_subject"] = subjects[sha]
