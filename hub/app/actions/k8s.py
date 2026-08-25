"""Kubernetes executors: ephemeral writes only (docs/control-plane.md)."""

from sqlalchemy import select

from app.actions.runner import ActionContext, ActionSpec
from app.actions.targets import K8sTarget, Target
from app.db import session_scope
from app.k8s import ops
from app.models import K8sCluster

WORKLOAD_KINDS = {"deployment", "statefulset", "daemonset"}


def _require_cluster(cluster_id: int) -> None:
    with session_scope() as session:
        cluster = session.scalar(select(K8sCluster).where(K8sCluster.id == cluster_id))
        if cluster is None:
            raise LookupError(f"cluster {cluster_id} not found")
        if not cluster.enabled:
            raise PermissionError("cluster is disabled")


def _validator(kinds: set[str]):  # noqa: ANN202
    def validate(state, target: Target, params: dict) -> None:  # noqa: ANN001
        if not isinstance(target, K8sTarget):
            raise ValueError("k8s actions need a k8s:<cluster>:<kind>:<ns>:<name> target")
        if target.kind not in kinds:
            allowed = ", ".join(sorted(kinds))
            raise ValueError(f"this action applies to {allowed}, not {target.kind}")
        _require_cluster(target.cluster_id)

    return validate


async def restart(ctx: ActionContext) -> dict | None:
    assert isinstance(ctx.target, K8sTarget)
    t = ctx.target
    return await ops.rolling_restart(t.cluster_id, t.kind, t.namespace, t.name, ctx.log)


async def delete_pod(ctx: ActionContext) -> dict | None:
    assert isinstance(ctx.target, K8sTarget)
    t = ctx.target
    ctx.log(f"$ kubectl -n {t.namespace} delete pod {t.name}\n")
    await ops.delete_pod(t.cluster_id, t.namespace, t.name)
    return {"pod": t.name}


async def run_cronjob(ctx: ActionContext) -> dict | None:
    assert isinstance(ctx.target, K8sTarget)
    t = ctx.target
    ctx.log(f"$ kubectl -n {t.namespace} create job --from=cronjob/{t.name}\n")
    job = await ops.run_cronjob(t.cluster_id, t.namespace, t.name)
    ctx.log(f"job/{job} created\n")
    return {"job": job}


def register(runner) -> None:  # noqa: ANN001
    runner.register(
        "k8s.restart",
        ActionSpec(run=restart, validate=_validator(WORKLOAD_KINDS), timeout_s=330.0),
    )
    runner.register(
        "k8s.pod.delete", ActionSpec(run=delete_pod, validate=_validator({"pod"}), timeout_s=60.0)
    )
    runner.register(
        "k8s.cronjob.run",
        ActionSpec(run=run_cronjob, validate=_validator({"cronjob"}), timeout_s=60.0),
    )
