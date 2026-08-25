"""Declarative executors (docs/control-plane.md, F12): a new service is a
commit of scaffolded files, scale/suspend/config/secrets are line edits in
the app's manifests, removal deletes them — and every one is followed until
ArgoCD or the node's agent has applied it."""

import asyncio
import time

import httpx

from app.actions import docker as docker_actions
from app.actions.gitops import (
    _compose_of,
    _deploy_docker,
    _follow_k8s,
    _gitops,
    _k8s_location,
    _requested_ip,
    _tracked_compose,
)
from app.actions.k8s import _require_cluster
from app.actions.runner import ActionContext, ActionFailed, ActionSpec
from app.actions.targets import DockerTarget, K8sTarget, Target, target_str
from app.gitops import declarative as repo_layout
from app.gitops import files, scaffold, sops
from app.k8s import argo, ops

EDITABLE_KINDS = {"deployment", "statefulset", "daemonset", "cronjob"}
WORKLOAD_MANIFEST_KINDS = {
    "deployment": "Deployment",
    "statefulset": "StatefulSet",
    "daemonset": "DaemonSet",
    "cronjob": "CronJob",
}
RESTARTABLE_KINDS = {"deployment", "statefulset", "daemonset"}
CREATE_WAIT_S = 900.0
REMOVE_WAIT_S = 600.0


# ── validators ───────────────────────────────────────────────────────────────


def _expected_target(spec: scaffold.Spec) -> str:
    if isinstance(spec, scaffold.K8sSpec):
        return f"k8s:{spec.cluster_id}:deployment:{spec.namespace}:{spec.name}"
    return f"docker:{spec.node_uuid}:{spec.name}"


def _validate_create(state, target: Target, params: dict) -> None:  # noqa: ANN001
    facade = _gitops()
    spec = scaffold.parse_spec(params)
    expected = _expected_target(spec)
    if target_str(target) != expected:
        raise ValueError(f"target must be {expected}")
    scaffold.preview(facade.repo, params)  # existence + rendering
    if isinstance(spec, scaffold.K8sSpec):
        _require_cluster(spec.cluster_id)
    else:
        docker_actions.require_control(state, spec.node_uuid)
        if repo_layout.clone_root(spec.node_uuid) is None:
            raise PermissionError(
                "no tracked compose project on this node yet — the node must already run "
                "something out of a clone of the GitOps repo"
            )


def _validate_remove(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if isinstance(target, K8sTarget):
        if target.kind not in EDITABLE_KINDS:
            raise ValueError(f"cannot remove a {target.kind}")
        _k8s_location(target)
    elif isinstance(target, DockerTarget):
        docker_actions.require_control(state, target.node_uuid)
        _tracked_compose(target)
    else:
        raise ValueError("app.remove applies to docker and k8s targets")


def _k8s_validator(kinds: set[str], check):  # noqa: ANN001, ANN202
    def validate(state, target: Target, params: dict) -> None:  # noqa: ANN001
        if not isinstance(target, K8sTarget):
            raise ValueError("this action needs a k8s target")
        if target.kind not in kinds:
            raise ValueError(
                f"this action applies to {', '.join(sorted(kinds))}, not {target.kind}"
            )
        check(params)
        _k8s_location(target)

    return validate


def _check_replicas(params: dict) -> None:
    replicas = params.get("replicas")
    if not isinstance(replicas, int) or isinstance(replicas, bool) or replicas < 0:
        raise ValueError("params.replicas must be an integer >= 0")


def _check_suspended(params: dict) -> None:
    if not isinstance(params.get("suspended"), bool):
        raise ValueError("params.suspended must be true or false")


def _check_data(params: dict, allow_none: bool) -> dict:
    data = params.get("data")
    if not isinstance(data, dict) or not data:
        raise ValueError("params.data must be a non-empty {key: value} map")
    out: dict = {}
    for key, value in data.items():
        if not scaffold.ENV_KEY_RE.match(str(key)):
            raise ValueError(f"{key!r} is not a valid key name")
        if value is None and allow_none:
            out[str(key)] = None
        elif isinstance(value, str | int | float | bool):
            out[str(key)] = str(value).lower() if isinstance(value, bool) else str(value)
        else:
            raise ValueError(f"{key}: value must be a string")
    return out


def _check_config(params: dict) -> None:
    _check_data(params, allow_none=True)


def _check_secret(params: dict) -> None:
    _check_data(params, allow_none=False)
    if not sops.available():
        raise PermissionError("sops is not installed on the hub — secrets cannot be written")


def _validate_secret(state, target: Target, params: dict) -> None:  # noqa: ANN001
    _k8s_validator(EDITABLE_KINDS, _check_secret)(state, target, params)
    assert isinstance(target, K8sTarget)
    facade = _gitops()
    folder = _k8s_location(target)["path"]
    if sops.recipient_for(facade.repo.path, f"{folder}/secret.yaml") is None:
        raise LookupError(f"no .sops.yaml rule matches {folder}/secret.yaml")


# ── waits ────────────────────────────────────────────────────────────────────


async def _application_exists(cluster_id: int, name: str) -> bool:
    client = ops.client_for(cluster_id)
    try:
        await client.get(argo.app_path(argo.DEFAULT_NAMESPACE, name))
        return True
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return False
        raise
    finally:
        await client.close()


async def _wait_application(
    ctx: ActionContext, cluster_id: int, name: str, present: bool, timeout_s: float
) -> None:
    deadline = time.monotonic() + timeout_s
    while (await _application_exists(cluster_id, name)) != present:
        if time.monotonic() > deadline:
            state = "appear" if present else "disappear"
            raise TimeoutError(f"argocd/{name} did not {state} in {int(timeout_s)}s")
        await asyncio.sleep(argo.POLL_INTERVAL_S)


async def _restart(ctx: ActionContext) -> None:
    assert isinstance(ctx.target, K8sTarget)
    t = ctx.target
    if t.kind in RESTARTABLE_KINDS:
        await ops.rolling_restart(t.cluster_id, t.kind, t.namespace, t.name, ctx.log)


def _fail_after_commit(sha: str, result: dict, exc: Exception) -> ActionFailed:
    result["rollback"] = {"commit": sha, "revert_kind": "gitops.revert"}
    return ActionFailed(str(exc)[:500] or "deploy failed", result)


# ── executors ────────────────────────────────────────────────────────────────


async def app_create(ctx: ActionContext) -> dict:
    facade = _gitops()
    spec = scaffold.parse_spec(ctx.params)
    ciphertext: str | None = None
    if isinstance(spec, scaffold.K8sSpec):
        plan = scaffold.preview(facade.repo, ctx.params)
        if plan.get("secret"):
            recipient = sops.recipient_for(facade.repo.path, plan["secret"]["path"])
            assert recipient is not None
            ciphertext = await sops.encrypt(plan["secret"]["plaintext"], recipient)
            ctx.log(f"encrypted {plan['secret']['path']} for {recipient[:12]}…\n")
    rendered: dict = {}

    def edit(repo) -> dict[str, str | None]:  # noqa: ANN001
        rendered.update(scaffold.preview(repo, ctx.params))
        out: dict[str, str | None] = dict(rendered["files"])
        if rendered.get("secret") and ciphertext is not None:
            out[rendered["secret"]["path"]] = ciphertext
        return out

    scope = spec.namespace if isinstance(spec, scaffold.K8sSpec) else spec.project_dir
    sha, changed = await facade.commit(
        kind="app.create",
        target=ctx.target_str,
        message=f"feat({scope}): add {spec.name}",
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    for warning in rendered.get("warnings", []):
        ctx.log(f"note: {warning}\n")
    result: dict = {"commit": sha, "files": changed, "warnings": rendered.get("warnings", [])}
    try:
        if isinstance(spec, scaffold.K8sSpec):
            ctx.log(f"waiting for argocd/{spec.name} to be created by the root app\n")
            await _wait_application(ctx, spec.cluster_id, spec.name, True, CREATE_WAIT_S)
            repo = facade.repo
            result["deploy"] = await argo.wait_synced(
                spec.cluster_id,
                spec.name,
                sha,
                ctx.log,
                timeout_s=CREATE_WAIT_S,
                is_ancestor=repo.is_ancestor if repo is not None else None,
            )
        else:
            root = repo_layout.clone_root(spec.node_uuid)
            if root is None:
                raise LookupError("no clone of the GitOps repo on this node")
            working_dir = f"{root}/{spec.project_dir}"
            compose = {
                "project": spec.name,
                "working_dir": working_dir,
                "config_files": [f"{working_dir}/{spec.compose_file}"],
            }
            result["deploy"] = await _deploy_docker(ctx, compose, pull=True, whole=True)
    except Exception as exc:  # noqa: BLE001 — the commit stays, offer the way back
        raise _fail_after_commit(sha, result, exc) from exc
    return result


async def app_remove(ctx: ActionContext) -> dict:
    facade = _gitops()
    if isinstance(ctx.target, K8sTarget):
        return await _remove_k8s(ctx, facade)
    assert isinstance(ctx.target, DockerTarget)
    return await _remove_docker(ctx, facade)


async def _remove_k8s(ctx: ActionContext, facade) -> dict:  # noqa: ANN001
    target = ctx.target
    assert isinstance(target, K8sTarget)
    location = _k8s_location(target)
    folder = location["path"]
    app_name = location.get("argo") or target.name
    removed: list[str] = []

    def edit(repo) -> dict[str, str | None]:  # noqa: ANN001
        removed.clear()
        removed.extend(repo_layout.folder_files(repo, folder))
        app_file = repo_layout.find_application_file(repo, app_name, target.namespace)
        if app_file:
            removed.append(app_file)
        if not removed:
            raise LookupError(f"nothing to remove under {folder}")
        return dict.fromkeys(removed)

    sha, changed = await facade.commit(
        kind="app.remove",
        target=ctx.target_str,
        message=f"chore({target.namespace}): remove {target.name}",
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: removed {', '.join(changed)}\n")
    result: dict = {"commit": sha, "files": changed}
    try:
        if location.get("argo"):
            ctx.log(f"waiting for argocd/{app_name} to be pruned\n")
            await argo.refresh(target.cluster_id, app_name)
            await _wait_application(ctx, target.cluster_id, app_name, False, REMOVE_WAIT_S)
        else:
            ctx.log("no ArgoCD Application — the cluster prunes on its own schedule\n")
    except Exception as exc:  # noqa: BLE001
        raise _fail_after_commit(sha, result, exc) from exc
    return result


async def _remove_docker(ctx: ActionContext, facade) -> dict:  # noqa: ANN001
    target = ctx.target
    assert isinstance(target, DockerTarget)
    compose = _tracked_compose(target)
    container_id, _, _ = _compose_of(target)
    service = compose.get("service") or target.name

    def edit(repo) -> dict[str, str | None]:  # noqa: ANN001
        location = facade.mapper.docker(compose) if facade.mapper else None
        if location is None or not location.get("file"):
            raise LookupError("compose file not found in the repo")
        text = repo.read(location["file"])
        return {location["file"]: files.remove_compose_service(text, service)}

    sha, changed = await facade.commit(
        kind="app.remove",
        target=ctx.target_str,
        message=f"chore({compose.get('project') or target.name}): remove {target.name}",
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    result: dict = {"commit": sha, "files": changed}
    rpc, registry = ctx.state.agent_rpc, ctx.state.agent_registry
    try:
        ctx.log(f"$ docker stop {target.name}\n")
        await rpc.request(
            registry,
            target.node_uuid,
            f"a-{ctx.id}",
            "docker.stop",
            {"container_id": container_id, "name": target.name, "timeout": 10},
            on_log=ctx.log,
            timeout=120,
        )
        ctx.log(f"$ docker rm {target.name}\n")
        await rpc.request(
            registry,
            target.node_uuid,
            f"a-{ctx.id}",
            "docker.remove",
            {"container_id": container_id, "name": target.name},
            on_log=ctx.log,
            timeout=120,
        )
        result["deploy"] = await _deploy_docker(ctx, compose, pull=False, whole=True)
    except Exception as exc:  # noqa: BLE001
        raise _fail_after_commit(sha, result, exc) from exc
    return result


async def _edit_manifest(
    ctx: ActionContext, kind: str, message: str, transform, restart: bool = False
) -> dict:  # noqa: ANN001
    """Commit `transform(text)` of the workload's manifest, then follow ArgoCD."""
    facade = _gitops()
    target = ctx.target
    assert isinstance(target, K8sTarget)

    def edit(repo) -> dict[str, str | None]:  # noqa: ANN001
        location = _k8s_location(target)
        if not location.get("file"):
            raise LookupError("manifest not found in the repo")
        return {location["file"]: transform(repo.read(location["file"]))}

    sha, changed = await facade.commit(
        kind=kind,
        target=ctx.target_str,
        message=message,
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    result: dict = {"commit": sha, "files": changed}
    try:
        followed = await _follow_k8s(ctx, sha)
        if followed:
            result["deploy"] = followed
        if restart:
            await _restart(ctx)
    except Exception as exc:  # noqa: BLE001
        raise _fail_after_commit(sha, result, exc) from exc
    return result


def _app_of(target: K8sTarget) -> str:
    return repo_layout.app_label(_k8s_location(target)["path"], target.name)


async def scale(ctx: ActionContext) -> dict:
    target = ctx.target
    assert isinstance(target, K8sTarget)
    replicas = int(ctx.params["replicas"])
    result = await _edit_manifest(
        ctx,
        "scale",
        f"chore({_app_of(target)}): scale {target.name} to {replicas}",
        lambda text: files.set_replicas(text, target.name, replicas),
    )
    return {**result, "replicas": replicas}


async def cronjob_suspend(ctx: ActionContext) -> dict:
    target = ctx.target
    assert isinstance(target, K8sTarget)
    suspended = bool(ctx.params["suspended"])
    verb = "suspend" if suspended else "resume"
    result = await _edit_manifest(
        ctx,
        "suspend",
        f"chore({_app_of(target)}): {verb} {target.name}",
        lambda text: files.set_suspend(text, target.name, suspended),
    )
    return {**result, "suspended": suspended}


async def config_set(ctx: ActionContext) -> dict:
    facade = _gitops()
    target = ctx.target
    assert isinstance(target, K8sTarget)
    data = _check_data(ctx.params, allow_none=True)
    restart = bool(ctx.params.get("restart", True))
    location = _k8s_location(target)
    folder = location["path"]

    def edit(repo) -> dict[str, str | None]:  # noqa: ANN001
        found = repo_layout.find_doc(repo, folder, {"ConfigMap"})
        if found is not None:
            rel, doc, text = found
            return {rel: files.set_mapping_entries(text, doc, "data", data)}
        values = {k: v for k, v in data.items() if v is not None}
        if not values:
            raise LookupError(f"no ConfigMap in {folder} to remove keys from")
        kustomization = f"{folder}/kustomization.yaml"
        if not repo.exists(kustomization):
            raise LookupError(f"{folder} has no ConfigMap and no kustomization.yaml to add one")
        rendered = scaffold.render(
            "k8s/configmap.yaml",
            name=target.name,
            namespace=target.namespace,
            configmap_data_block=scaffold.block(
                [f"  {k}: {files.quote(v)}" for k, v in values.items()]
            ),
        )
        out: dict[str, str | None] = {
            f"{folder}/configmap.yaml": rendered,
            kustomization: files.kustomization_add(
                repo.read(kustomization), "resources", "configmap.yaml"
            ),
        }
        # A ConfigMap nobody reads is decoration: wire it into the workload.
        manifest = location.get("file")
        if manifest:
            text = repo.read(manifest)
            doc = files.find_doc(text, {WORKLOAD_MANIFEST_KINDS[target.kind]}, target.name)
            wired = files.add_env_from(text, doc, "configMapRef", f"{target.name}-config")
            if wired != text:
                out[manifest] = wired
        return out

    sha, changed = await facade.commit(
        kind="config.set",
        target=ctx.target_str,
        message=f"chore({repo_layout.app_label(folder, target.name)}): configure {target.name}",
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    result: dict = {"commit": sha, "files": changed, "keys": sorted(data)}
    try:
        followed = await _follow_k8s(ctx, sha)
        if followed:
            result["deploy"] = followed
        if restart:
            await _restart(ctx)
    except Exception as exc:  # noqa: BLE001
        raise _fail_after_commit(sha, result, exc) from exc
    return result


def _secret_manifest(name: str, namespace: str, data: dict[str, str]) -> str:
    lines = [
        "apiVersion: v1",
        "kind: Secret",
        "metadata:",
        f"  name: {name}",
        f"  namespace: {namespace}",
        "type: Opaque",
        "stringData:",
        *[f"  {k}: {files.quote(v)}" for k, v in data.items()],
    ]
    return "\n".join(lines) + "\n"


async def secret_set(ctx: ActionContext) -> dict:
    facade = _gitops()
    target = ctx.target
    assert isinstance(target, K8sTarget)
    data = _check_data(ctx.params, allow_none=False)
    location = _k8s_location(target)
    folder = location["path"]
    repo = facade.repo
    existing = repo_layout.find_doc(repo, folder, {"Secret"})
    secret_path = existing[0] if existing else f"{folder}/secret.yaml"
    secret_name = (existing[1].name if existing else None) or f"{target.name}-secrets"
    recipient = sops.recipient_for(repo.path, secret_path)
    if recipient is None:
        raise LookupError(f"no .sops.yaml rule matches {secret_path}")
    ciphertext = await sops.encrypt(
        _secret_manifest(secret_name, target.namespace, data), recipient
    )
    ctx.log(f"encrypted {secret_path} ({len(data)} key(s)) for {recipient[:12]}…\n")

    def edit(repo) -> dict[str, str | None]:  # noqa: ANN001
        out: dict[str, str | None] = {secret_path: ciphertext}
        generator = f"{folder}/secret-generator.yaml"
        if not repo.exists(generator):
            out[generator] = scaffold.render("k8s/secret-generator.yaml")
        kustomization = f"{folder}/kustomization.yaml"
        if repo.exists(kustomization):
            text = repo.read(kustomization)
            updated = files.kustomization_add(text, "generators", "secret-generator.yaml")
            if updated != text:
                out[kustomization] = updated
        return out

    app = repo_layout.app_label(folder, target.name)
    sha, changed = await facade.commit(
        kind="secret.set",
        target=ctx.target_str,
        message=f"chore({app}): set secrets for {target.name}",
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    result: dict = {"commit": sha, "files": changed, "keys": sorted(data)}
    try:
        followed = await _follow_k8s(ctx, sha)
        if followed:
            result["deploy"] = followed
        await _restart(ctx)
    except Exception as exc:  # noqa: BLE001
        raise _fail_after_commit(sha, result, exc) from exc
    return result


def register(runner) -> None:  # noqa: ANN001
    runner.register(
        "gitops.app.create",
        ActionSpec(run=app_create, validate=_validate_create, timeout_s=1200.0),
    )
    runner.register(
        "gitops.app.remove",
        ActionSpec(run=app_remove, validate=_validate_remove, timeout_s=900.0),
    )
    runner.register(
        "k8s.scale",
        ActionSpec(
            run=scale,
            validate=_k8s_validator({"deployment", "statefulset"}, _check_replicas),
            timeout_s=660.0,
        ),
    )
    runner.register(
        "k8s.cronjob.suspend",
        ActionSpec(
            run=cronjob_suspend,
            validate=_k8s_validator({"cronjob"}, _check_suspended),
            timeout_s=660.0,
        ),
    )
    runner.register(
        "gitops.config.set",
        ActionSpec(
            run=config_set,
            validate=_k8s_validator(EDITABLE_KINDS, _check_config),
            timeout_s=900.0,
        ),
    )
    runner.register(
        "gitops.secret.set",
        ActionSpec(run=secret_set, validate=_validate_secret, timeout_s=900.0),
    )
