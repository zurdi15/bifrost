"""Declarative executors (docs/control-plane.md, F10): the ones that change
Git and then follow the deploy, plus the Docker deploy/recreate and ArgoCD
operations they lean on."""

import json
import posixpath

from sqlalchemy import select

from app.actions import docker as docker_actions
from app.actions.runner import ActionContext, ActionFailed, ActionSpec
from app.actions.targets import BatchTarget, DockerTarget, K8sTarget, Target, parse_target
from app.actions.targets import target_str as _target_str
from app.db import session_scope
from app.gitops import files
from app.gitops import worker as gitops
from app.k8s import argo, ops
from app.models import Action, Container, GitopsCommit, K8sCluster, Node

WORKLOAD_KINDS = {"deployment", "statefulset", "daemonset", "cronjob"}


# ── lookups ──────────────────────────────────────────────────────────────────


def _gitops() -> gitops.Gitops:
    if gitops.current is None or not gitops.current.configured:
        raise PermissionError("no GitOps repo configured (BIFROST_GITOPS_REPO)")
    return gitops.current


def _compose_of(target: DockerTarget) -> tuple[str, str, dict | None]:
    """(container_id, image, compose) for the target's current container."""
    with session_scope() as session:
        row = session.execute(
            select(Container.container_id, Container.image, Container.compose_json)
            .join(Node, Container.node_id == Node.id)
            .where(Node.uuid == target.node_uuid, Container.name == target.name)
        ).first()
    if row is None:
        raise LookupError(f"no container {target.name!r} on node {target.node_uuid}")
    return row[0], row[1] or "", json.loads(row[2]) if row[2] else None


def _tracked_compose(target: DockerTarget) -> dict:
    _, _, compose = _compose_of(target)
    if not compose:
        raise PermissionError(
            f"{target.name} is not managed by compose — use 'recreate' to change its image"
        )
    fields = _gitops().docker_fields(compose, "")
    if not fields["clone"] or not fields["clone"]["tracked"]:
        raise PermissionError(f"{target.name}'s compose project is not a clone of the GitOps repo")
    return compose


def _k8s_location(target: K8sTarget) -> dict:
    with session_scope() as session:
        cluster = session.get(K8sCluster, target.cluster_id)
        if cluster is None:
            raise LookupError(f"cluster {target.cluster_id} not found")
        if not cluster.enabled:
            raise PermissionError("cluster is disabled")
    mapper = _gitops().mapper
    assert mapper is not None
    location = mapper.k8s(
        target.kind, target.namespace, target.name, gitops.argo_rows(target.cluster_id)
    )
    if location is None:
        raise LookupError(
            f"{target.kind}/{target.name} was not found in the GitOps repo "
            f"(namespace {target.namespace})"
        )
    return location


def _argo_app_for(target: K8sTarget) -> str:
    app = _k8s_location(target).get("argo")
    if not app:
        raise LookupError(f"no ArgoCD Application deploys {target.kind}/{target.name}")
    return app


# ── validators ───────────────────────────────────────────────────────────────


def _validate_image_set(state, target: Target, params: dict) -> None:  # noqa: ANN001
    image = str(params.get("image") or "").strip()
    if not image or " " in image:
        raise ValueError("params.image must be an image reference like repo/name:tag")
    if isinstance(target, DockerTarget):
        docker_actions.require_control(state, target.node_uuid)
        _tracked_compose(target)
    elif isinstance(target, K8sTarget):
        if target.kind not in WORKLOAD_KINDS:
            raise ValueError(f"cannot set the image of a {target.kind}")
        _k8s_location(target)
    else:
        raise ValueError("image.set applies to docker and k8s targets")


def _validate_revert(state, target: Target, params: dict) -> None:  # noqa: ANN001
    sha = str(params.get("commit") or "").strip()
    if not sha:
        raise ValueError("params.commit is required")
    _gitops()
    with session_scope() as session:
        row = session.scalar(
            select(GitopsCommit).where(GitopsCommit.sha.startswith(sha)).order_by(GitopsCommit.id)
        )
    if row is None:
        raise LookupError(f"commit {sha[:7]} was not made by bifrost")
    if row.target != target_str(target):
        raise ValueError(f"commit {sha[:7]} belongs to another service ({row.target})")
    if row.reverted_by:
        raise ValueError(f"commit {sha[:7]} was already reverted")
    if isinstance(target, DockerTarget):
        docker_actions.require_control(state, target.node_uuid)


def _validate_deploy(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, DockerTarget):
        raise ValueError("compose.deploy needs a docker target")
    docker_actions.require_control(state, target.node_uuid)
    _tracked_compose(target)


def _validate_recreate(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, DockerTarget):
        raise ValueError("docker.recreate needs a docker target")
    docker_actions.require_control(state, target.node_uuid)
    _, _, compose = _compose_of(target)
    if compose:
        raise PermissionError(
            f"{target.name} is managed by compose ({compose.get('project')}) — "
            "change the image in Git instead"
        )


def _validate_argo(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, K8sTarget):
        raise ValueError("ArgoCD actions need a k8s target")
    _argo_app_for(target)


def target_str(target: Target) -> str:
    return _target_str(target)


# ── follow-ups ───────────────────────────────────────────────────────────────


async def _deploy_docker(ctx: ActionContext, compose: dict, pull: bool, whole: bool) -> dict:
    assert isinstance(ctx.target, DockerTarget)
    params: dict = {
        "working_dir": compose.get("working_dir"),
        "config_files": compose.get("config_files") or [],
        "pull": pull,
    }
    if not whole and compose.get("service"):
        params["service"] = compose["service"]
    ctx.log(f"$ deploy {compose.get('project')} on {ctx.target.node_uuid[:8]}\n")
    return await ctx.state.agent_rpc.request(
        ctx.state.agent_registry,
        ctx.target.node_uuid,
        f"a-{ctx.id}",
        "compose.deploy",
        params,
        on_log=ctx.log,
        timeout=None,
    )


async def _follow_k8s(ctx: ActionContext, sha: str | None) -> dict | None:
    assert isinstance(ctx.target, K8sTarget)
    try:
        app = _argo_app_for(ctx.target)
    except LookupError:
        ctx.log(
            "no ArgoCD Application deploys this workload: the commit is pushed, "
            "the cluster applies it on its own schedule\n"
        )
        return None
    ctx.log(f"$ argocd app get {app} --refresh\n")
    await argo.refresh(ctx.target.cluster_id, app)
    repo = _gitops().repo
    return await argo.wait_synced(
        ctx.target.cluster_id,
        app,
        sha,
        ctx.log,
        is_ancestor=repo.is_ancestor if repo is not None else None,
    )


async def _follow(ctx: ActionContext, sha: str, compose: dict | None) -> dict | None:
    if isinstance(ctx.target, DockerTarget):
        assert compose is not None
        return await _deploy_docker(ctx, compose, pull=True, whole=False)
    return await _follow_k8s(ctx, sha)


# ── executors ────────────────────────────────────────────────────────────────


def select_image_entry(images: list[dict], match: str | None, new_image: str) -> dict | None:
    """Which image line an update rewrites: the named container's; else the
    line with the new image's repository (a bump never crosses repositories,
    so an initContainer's busybox is never mistaken for the app); else the
    first."""
    if not images:
        return None
    if match:
        entry = next((i for i in images if i["container"] == match), None)
        if entry is not None:
            return entry
    wanted = files.parse_ref(new_image)[0]
    entry = next((i for i in images if files.parse_ref(i["image"])[0] == wanted), None)
    return entry or images[0]


async def image_set(ctx: ActionContext) -> dict:
    facade = _gitops()
    new_image = str(ctx.params["image"]).strip()
    deploy = bool(ctx.params.get("deploy", True))
    container = ctx.params.get("container") or None
    compose: dict | None = None

    if isinstance(ctx.target, DockerTarget):
        compose = _tracked_compose(ctx.target)
        fmt = "compose"
        app_name = compose.get("project") or ctx.target.name
        match = compose.get("service") or ctx.target.name

        def locate(repo) -> dict:  # noqa: ANN001
            location = facade.mapper.docker(compose) if facade.mapper else None
            if location is None or not location.get("file"):
                raise LookupError("compose file not found in the repo")
            return location
    else:
        assert isinstance(ctx.target, K8sTarget)
        fmt = "k8s"
        match = container
        app_name = None

        def locate(repo) -> dict:  # noqa: ANN001
            location = _k8s_location(ctx.target)  # type: ignore[arg-type]
            if not location.get("file"):
                raise LookupError("manifest not found in the repo")
            return location

    change: dict = {}

    def edit(repo) -> dict[str, str]:  # noqa: ANN001
        location = locate(repo)
        text = repo.read(location["file"])
        images = files.find_images(text, fmt)
        if fmt == "k8s":
            images = [i for i in images if _same_doc(i, location)] or images
        entry = select_image_entry(images, match, new_image)
        if entry is None:
            raise LookupError(f"no image line in {location['file']}")
        if "$" in entry["image"]:
            raise ValueError(f"{location['file']}:{entry['line']} is templated — edit it by hand")
        if entry["image"] == new_image:
            raise ValueError(f"{location['file']} already says {new_image}")
        change.update(file=location["file"], old=entry["image"], path=location["path"])
        return {location["file"]: files.replace_image(text, entry["line"], new_image)}

    def message() -> str:
        app = app_name or posixpath.basename(change.get("path") or ctx.target.name)
        old_tag = files.parse_ref(change["old"])[1] or change["old"]
        new_tag = files.parse_ref(new_image)[1] or new_image
        verb = "adopt" if not deploy else "bump"
        return f"chore({app}): {verb} {match or ctx.target.name} {old_tag} → {new_tag}"

    # The edit runs inside commit() (on a fresh checkout, retried on a race),
    # so the message is built lazily from what the edit found.
    sha, changed = await facade.commit(
        kind="image.set",
        target=ctx.target_str,
        message=message,
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    result = {"commit": sha, "file": change["file"], "old": change["old"], "new": new_image}
    if deploy:
        try:
            followed = await _follow(ctx, sha, compose)
        except Exception as exc:  # noqa: BLE001 — the commit stays, offer the way back
            result["rollback"] = {"commit": sha, "revert_kind": "gitops.revert"}
            raise ActionFailed(str(exc)[:500] or "deploy failed", result) from exc
        if followed:
            result["deploy"] = followed
    else:
        ctx.log("adopted into Git — no deploy requested\n")
    return result


def _same_doc(image: dict, location: dict) -> bool:
    return any(i["line"] == image["line"] for i in location.get("images", []))


async def revert(ctx: ActionContext) -> dict:
    facade = _gitops()
    prefix = str(ctx.params["commit"]).strip()
    with session_scope() as session:
        row = session.scalar(
            select(GitopsCommit)
            .where(GitopsCommit.sha.startswith(prefix))
            .order_by(GitopsCommit.id)
        )
        if row is None:
            raise LookupError(f"commit {prefix[:7]} was not made by bifrost")
        sha, message = row.sha, row.message
    compose = _tracked_compose(ctx.target) if isinstance(ctx.target, DockerTarget) else None
    new_sha = await facade.revert(
        sha=sha, target=ctx.target_str, action_id=ctx.id, requested_ip=_requested_ip(ctx)
    )
    ctx.log(f"reverted {sha[:7]} ({message}) as {new_sha[:7]}\n")
    result = {"commit": new_sha, "reverted": sha}
    if isinstance(ctx.target, BatchTarget):
        # A batch commit's follow-ups are those of the services it touched.
        items = _batch_items_of(sha)
        result["items"] = await _batch_followups(ctx, new_sha, items)
        if any(not i["ok"] for i in result["items"]):
            raise ActionFailed(_batch_error(result["items"]), result)
        return result
    followed = await _follow(ctx, new_sha, compose)
    if followed:
        result["deploy"] = followed
    return result


# ── batch update (F11) ───────────────────────────────────────────────────────


def _batch_items_of(sha: str) -> list[dict]:
    with session_scope() as session:
        row = session.scalar(select(GitopsCommit).where(GitopsCommit.sha == sha))
        if row is None or row.action_id is None:
            return []
        action = session.get(Action, row.action_id)
        if action is None:
            return []
        return list(json.loads(action.params_json or "{}").get("items") or [])


def _batch_error(items: list[dict]) -> str:
    failed = [f"{i['target']}: {i['error']}" for i in items if not i["ok"]]
    return f"{len(failed)} of {len(items)} deploys failed — " + "; ".join(failed)[:400]


def _item_location(state, target: Target) -> dict:  # noqa: ANN001
    """The Git location of one batch item, plus what it runs."""
    if isinstance(target, DockerTarget):
        docker_actions.require_control(state, target.node_uuid)
        container_id, running, compose = _compose_of(target)
        compose = _tracked_compose(target)
        location = _gitops().mapper.docker(compose) if _gitops().mapper else None
        if location is None or not location.get("file"):
            raise LookupError(f"{target.name}: compose file not found in the repo")
        return {"fmt": "compose", "running": running, "compose": compose, **location}
    if isinstance(target, K8sTarget):
        if target.kind not in WORKLOAD_KINDS:
            raise ValueError(f"{target.name}: cannot set the image of a {target.kind}")
        location = _k8s_location(target)
        if not location.get("file"):
            raise LookupError(f"{target.kind}/{target.name}: manifest not found in the repo")
        with session_scope() as session:
            from app.models import K8sWorkload

            workload = session.scalar(
                select(K8sWorkload).where(
                    K8sWorkload.cluster_id == target.cluster_id,
                    K8sWorkload.kind == target.kind,
                    K8sWorkload.namespace == target.namespace,
                    K8sWorkload.name == target.name,
                )
            )
            images = json.loads(workload.images_json or "[]") if workload else []
        return {"fmt": "k8s", "running": images, "compose": None, **location}
    raise ValueError(f"{_target_str(target)}: not a docker or k8s service")


def _validate_update(state, target: Target, params: dict) -> None:  # noqa: ANN001
    if not isinstance(target, BatchTarget):
        raise ValueError("gitops.update needs the gitops:batch target")
    items = params.get("items") or []
    if not isinstance(items, list) or not items:
        raise ValueError("params.items must list {target, image} entries")
    _gitops()
    problems: list[str] = []
    for item in items:
        try:
            parsed = parse_target(str(item.get("target") or ""))
            image = str(item.get("image") or "").strip()
            if not image or " " in image:
                raise ValueError("image must be repo/name:tag")
            location = _item_location(state, parsed)
            running = location["running"]
            running_names = {
                files.parse_ref(r)[0] for r in (running if isinstance(running, list) else [running])
            }
            if files.parse_ref(image)[0] not in running_names:
                raise ValueError(f"{image} is not the image this service runs")
        except (ValueError, LookupError, PermissionError) as exc:
            problems.append(str(exc))
    if problems:
        raise ValueError("; ".join(problems)[:600])


async def _batch_followups(ctx: ActionContext, sha: str, items: list[dict]) -> list[dict]:
    """Deploy every service a batch commit touched: one refresh + wait per
    ArgoCD Application, one compose deploy per (node, project). Every item
    gets an outcome; nothing stops at the first failure."""
    outcomes: dict[str, dict] = {i["target"]: {"target": i["target"], "ok": True} for i in items}
    argo_apps: dict[tuple[int, str], list[str]] = {}
    projects: dict[tuple[str, str], tuple[dict, list[str]]] = {}
    for item in items:
        target = parse_target(item["target"])
        try:
            if isinstance(target, K8sTarget):
                app = _k8s_location(target).get("argo")
                if not app:
                    ctx.log(
                        f"{item['target']}: no ArgoCD Application — cluster applies on its own\n"
                    )
                    continue
                argo_apps.setdefault((target.cluster_id, app), []).append(item["target"])
            elif isinstance(target, DockerTarget):
                compose = _tracked_compose(target)
                key = (target.node_uuid, compose.get("working_dir") or "")
                projects.setdefault(key, (compose, []))[1].append(item["target"])
        except (LookupError, PermissionError, ValueError) as exc:
            outcomes[item["target"]] = {"target": item["target"], "ok": False, "error": str(exc)}
    repo = _gitops().repo
    for (cluster_id, app), targets in argo_apps.items():
        try:
            ctx.log(f"$ argocd app get {app} --refresh\n")
            await argo.refresh(cluster_id, app)
            await argo.wait_synced(
                cluster_id,
                app,
                sha,
                ctx.log,
                is_ancestor=repo.is_ancestor if repo is not None else None,
            )
        except Exception as exc:  # noqa: BLE001 — reported per item
            for target in targets:
                outcomes[target] = {"target": target, "ok": False, "error": str(exc)[:300]}
    for (node_uuid, _working_dir), (compose, targets) in projects.items():
        params = {
            "working_dir": compose.get("working_dir"),
            "config_files": compose.get("config_files") or [],
            "pull": True,
        }
        ctx.log(f"$ deploy {compose.get('project')} on {node_uuid[:8]}\n")
        try:
            await ctx.state.agent_rpc.request(
                ctx.state.agent_registry,
                node_uuid,
                f"a-{ctx.id}",
                "compose.deploy",
                params,
                on_log=ctx.log,
                timeout=None,
            )
        except Exception as exc:  # noqa: BLE001 — reported per item
            for target in targets:
                outcomes[target] = {"target": target, "ok": False, "error": str(exc)[:300]}
    return [outcomes[i["target"]] for i in items]


async def update_batch(ctx: ActionContext) -> dict:
    facade = _gitops()
    items = [
        {"target": str(i["target"]), "image": str(i["image"]).strip()}
        for i in ctx.params.get("items") or []
    ]
    changes: list[dict] = []

    def edit(repo) -> dict[str, str]:  # noqa: ANN001
        changes.clear()
        texts: dict[str, str] = {}
        for item in items:
            target = parse_target(item["target"])
            location = _item_location(ctx.state, target)
            file = location["file"]
            text = texts.get(file) or repo.read(file)
            images = files.find_images(text, location["fmt"])
            if location["fmt"] == "k8s":
                images = [i for i in images if _same_doc(i, location)] or images
            wanted = files.parse_ref(item["image"])[0]
            entry = next((i for i in images if files.parse_ref(i["image"])[0] == wanted), None)
            if entry is None and location["fmt"] == "compose":
                entry = next((i for i in images if i["container"] == location.get("service")), None)
            if entry is None:
                raise LookupError(f"{item['target']}: no image line for {wanted} in {file}")
            if entry["image"] == item["image"]:
                raise ValueError(f"{file} already says {item['image']}")
            texts[file] = files.replace_image(text, entry["line"], item["image"])
            changes.append(
                {
                    "target": item["target"],
                    "name": getattr(target, "name", "?"),
                    "file": file,
                    "old": entry["image"],
                    "new": item["image"],
                }
            )
        return texts

    def message() -> str:
        parts = []
        for change in changes:
            old_tag = files.parse_ref(change["old"])[1] or change["old"]
            new_tag = files.parse_ref(change["new"])[1] or change["new"]
            parts.append(f"{change['name']} {old_tag}→{new_tag}")
        head = ", ".join(parts)
        if len(head) > 72:
            head = f"{len(parts)} images"
        return f"chore(images): {head}\n\n" + "\n".join(
            f"- {c['file']}: {c['old']} → {c['new']}" for c in changes
        )

    sha, changed = await facade.commit(
        kind="update",
        target=ctx.target_str,
        message=message,
        edit=edit,
        action_id=ctx.id,
        requested_ip=_requested_ip(ctx),
    )
    ctx.log(f"committed {sha[:7]}: {', '.join(changed)}\n")
    outcomes = await _batch_followups(ctx, sha, items)
    result = {"commit": sha, "items": outcomes, "changes": changes}
    if any(not o["ok"] for o in outcomes):
        result["rollback"] = {"commit": sha, "revert_kind": "gitops.revert"}
        raise ActionFailed(_batch_error(outcomes), result)
    return result


async def compose_deploy(ctx: ActionContext) -> dict:
    assert isinstance(ctx.target, DockerTarget)
    compose = _tracked_compose(ctx.target)
    whole = ctx.params.get("service") is False
    return await _deploy_docker(ctx, compose, pull=bool(ctx.params.get("pull")), whole=whole)


async def docker_recreate(ctx: ActionContext) -> dict:
    assert isinstance(ctx.target, DockerTarget)
    container_id, image, _ = _compose_of(ctx.target)
    params = {"container_id": container_id, "name": ctx.target.name}
    if ctx.params.get("image"):
        params["image"] = str(ctx.params["image"])
    ctx.log(f"$ recreate {ctx.target.name} ({params.get('image') or image})\n")
    return await ctx.state.agent_rpc.request(
        ctx.state.agent_registry,
        ctx.target.node_uuid,
        f"a-{ctx.id}",
        "docker.recreate",
        params,
        on_log=ctx.log,
        timeout=None,
    )


async def argo_refresh(ctx: ActionContext) -> dict:
    assert isinstance(ctx.target, K8sTarget)
    app = _argo_app_for(ctx.target)
    hard = bool(ctx.params.get("hard"))
    ctx.log(f"$ argocd app get {app} --{'hard-' if hard else ''}refresh\n")
    await argo.refresh(ctx.target.cluster_id, app, hard=hard)
    return {"app": app, "hard": hard}


async def argo_sync(ctx: ActionContext) -> dict:
    assert isinstance(ctx.target, K8sTarget)
    app = _argo_app_for(ctx.target)
    ctx.log(f"$ argocd app sync {app}\n")
    await argo.sync(ctx.target.cluster_id, app)
    synced = await argo.wait_synced(ctx.target.cluster_id, app, None, ctx.log)
    return {"app": app, **synced}


def _requested_ip(ctx: ActionContext) -> str | None:
    from app.models import Action

    with session_scope() as session:
        action = session.get(Action, ctx.id)
        return action.requested_ip if action is not None else None


def register(runner) -> None:  # noqa: ANN001
    runner.register(
        "gitops.image.set",
        ActionSpec(run=image_set, validate=_validate_image_set, timeout_s=900.0),
    )
    runner.register(
        "gitops.revert", ActionSpec(run=revert, validate=_validate_revert, timeout_s=900.0)
    )
    runner.register(
        "compose.deploy",
        ActionSpec(run=compose_deploy, validate=_validate_deploy, timeout_s=900.0),
    )
    runner.register(
        "docker.recreate",
        ActionSpec(run=docker_recreate, validate=_validate_recreate, timeout_s=1800.0),
    )
    runner.register(
        "argo.refresh", ActionSpec(run=argo_refresh, validate=_validate_argo, timeout_s=60.0)
    )
    runner.register(
        "argo.sync", ActionSpec(run=argo_sync, validate=_validate_argo, timeout_s=660.0)
    )
    runner.register(
        "gitops.update",
        ActionSpec(run=update_batch, validate=_validate_update, timeout_s=1800.0),
    )


def describe_events_for(ctx: ActionContext) -> list[dict]:
    """Warning events of the workload, for a failed deploy's log."""
    if not isinstance(ctx.target, K8sTarget):
        return []
    try:
        import asyncio

        return asyncio.run(
            ops.describe(
                ctx.target.cluster_id, ctx.target.kind, ctx.target.namespace, ctx.target.name
            )
        ).get("events", [])
    except Exception:  # noqa: BLE001
        return []
