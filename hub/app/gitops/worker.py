"""The hub's handle on the GitOps repo: one lock around every write, a fetch
loop for drift, the commit ledger, and the card fields (compose / clone /
git / drift) the serializers ask for. `current` is set by the app lifespan;
without a configured repo everything here answers "no Git" rather than
failing — the ephemeral layer must keep working."""

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable

from sqlalchemy import select

from app.bus import EventBus
from app.config import settings
from app.db import session_scope
from app.gitops import files
from app.gitops.mapping import Mapper, redact_url, same_repo
from app.gitops.repo import Edit, GitRepo
from app.models import GitopsCommit, K8sArgoApp

logger = logging.getLogger("bifrost.gitops")

current: "Gitops | None" = None


class Gitops:
    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self.lock = asyncio.Lock()
        self._repo: GitRepo | None = None
        self._mapper: Mapper | None = None
        self._status: dict = {"head": None, "fetched_at": None, "error": None}
        self._task: asyncio.Task | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    @property
    def configured(self) -> bool:
        return bool(settings.gitops_repo)

    @property
    def repo(self) -> GitRepo | None:
        if not self.configured:
            return None
        if self._repo is None or self._repo.url != settings.gitops_repo:
            self._repo = GitRepo(
                settings.gitops_dir / "repo",
                settings.gitops_repo,
                settings.gitops_branch,
                token=settings.gitops_token,
                ssh_key=settings.gitops_ssh_key,
                author=settings.gitops_author,
            )
            self._mapper = Mapper(self._repo)
        return self._repo

    @property
    def mapper(self) -> Mapper | None:
        return self._mapper if self.repo is not None else None

    async def start(self) -> None:
        self._task = asyncio.create_task(self.fetch_loop(), name="gitops-fetch")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def fetch_loop(self) -> None:
        while True:
            if self.configured:
                await self.fetch()
            await asyncio.sleep(max(settings.gitops_fetch_interval_s, 15))

    async def fetch(self) -> dict:
        repo = self.repo
        if repo is None:
            return self.status()
        async with self.lock:
            try:
                head = await repo.ensure()
                status = {"head": head, "fetched_at": int(time.time()), "error": None}
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — a status, not a crash
                logger.warning("gitops fetch failed: %s", exc)
                status = {**self._status, "error": str(exc)[:300]}
        changed = (status["head"], status["error"]) != (
            self._status["head"],
            self._status["error"],
        )
        self._status = status
        if changed:
            self.bus.publish("gitops.status", dict(status))
        return self.status()

    def status(self) -> dict:
        return {
            "configured": self.configured,
            "repo": redact_url(settings.gitops_repo),
            "branch": settings.gitops_branch,
            **self._status,
        }

    # ── writes ────────────────────────────────────────────────────────────

    async def commit(
        self,
        *,
        kind: str,
        target: str,
        message: "str | Callable[[], str]",
        edit: Edit,
        action_id: int | None = None,
        requested_ip: str | None = None,
    ) -> tuple[str, list[str]]:
        repo = self.repo
        if repo is None:
            raise PermissionError("no GitOps repo configured (BIFROST_GITOPS_REPO)")
        async with self.lock:
            sha, changed = await repo.commit(edit, message, _body(action_id, requested_ip, target))
        # The row keeps the resolved message the push actually used.
        resolved = (await repo.show(sha) or {}).get(
            "message", message if isinstance(message, str) else ""
        )
        self._record(sha, resolved, kind, target, changed, action_id)
        return sha, changed

    async def revert(
        self,
        *,
        sha: str,
        target: str,
        action_id: int | None = None,
        requested_ip: str | None = None,
    ) -> str:
        repo = self.repo
        if repo is None:
            raise PermissionError("no GitOps repo configured (BIFROST_GITOPS_REPO)")
        with session_scope() as session:
            original = session.scalar(select(GitopsCommit).where(GitopsCommit.sha == sha))
            if original is None:
                raise LookupError(f"commit {sha[:7]} was not made by bifrost")
            if original.reverted_by:
                raise ValueError(f"commit {sha[:7]} was already reverted")
            message = f"revert: {original.message}"
            files_changed = json.loads(original.files_json or "[]")
        async with self.lock:
            new_sha = await repo.revert(sha, message, _body(action_id, requested_ip, target))
        self._record(new_sha, message, "revert", target, files_changed, action_id)
        with session_scope() as session:
            original = session.scalar(select(GitopsCommit).where(GitopsCommit.sha == sha))
            if original is not None:
                original.reverted_by = new_sha
        return new_sha

    def _record(
        self,
        sha: str,
        message: str,
        kind: str,
        target: str,
        changed: list[str],
        action_id: int | None,
    ) -> None:
        with session_scope() as session:
            session.add(
                GitopsCommit(
                    sha=sha,
                    message=message,
                    kind=kind,
                    target=target,
                    files_json=json.dumps(changed),
                    action_id=action_id,
                )
            )
        if self._mapper is not None:
            self._mapper.invalidate()
        self._status = {**self._status, "head": sha}
        self.bus.publish(
            "gitops.commit",
            {
                "sha": sha,
                "message": message,
                "kind": kind,
                "target": target,
                "action_id": action_id,
            },
        )

    # ── card fields ───────────────────────────────────────────────────────

    def docker_fields(
        self, compose: dict | None, running_image: str, node_uuid: str | None = None
    ) -> dict:
        if not compose:
            return {"compose": None, "clone": None, "git": None, "drift": None}
        from app.gitops import clones

        repo = self.repo
        mapper = self.mapper
        tracked = self.configured and same_repo(compose.get("remote", ""), settings.gitops_repo)
        location = mapper.docker(compose) if mapper is not None and tracked else None
        clone = None
        if compose.get("remote"):
            clone = {
                "remote": compose.get("remote"),
                "head": compose.get("head") or None,
                "branch": compose.get("branch") or None,
                "behind": repo.behind(compose.get("head"))
                if repo is not None and tracked
                else None,
                "tracked": tracked,
                # What the node itself said about the clone (F13), when asked.
                **(
                    clones.current.for_card(node_uuid, compose.get("working_dir"))
                    if clones.current is not None and node_uuid
                    else {"dirty": None, "changes": None, "checked_at": None}
                ),
            }
        git = None
        if location is not None:
            git = {
                "path": location["path"],
                "file": location["file"],
                "image": location["image"],
                "line": location["line"],
                "argo": None,
            }
        return {
            "compose": {
                "project": compose.get("project"),
                "service": compose.get("service"),
                "working_dir": compose.get("working_dir"),
                "file": location["file"] if location else None,
            },
            "clone": clone,
            "git": git,
            "drift": files.image_drift(git["image"], running_image) if git else None,
        }

    def k8s_fields(
        self,
        cluster_id: int,
        kind: str,
        namespace: str,
        name: str,
        images: list[str],
        argo_apps: list[dict],
        container: str | None = None,
    ) -> dict:
        """git / drift / argo for a workload card. argo_apps: the cluster's
        rows as dicts (name, path, sync_status, health_status, revision)."""
        mapper = self.mapper
        location = mapper.k8s(kind, namespace, name, argo_apps) if mapper is not None else None
        git = None
        if location is not None:
            entry = _pick_image(location["images"], container, images)
            git = {
                "path": location["path"],
                "file": location["file"],
                "image": entry["image"] if entry else None,
                "line": entry["line"] if entry else None,
                "argo": location["argo"],
            }
        argo = None
        app_name = git["argo"] if git else None
        if app_name:
            row = next((a for a in argo_apps if a["name"] == app_name), None)
            if row is not None:
                argo = {
                    "name": row["name"],
                    "sync": row.get("sync_status"),
                    "health": row.get("health_status"),
                    "revision": row.get("revision"),
                }
        running = _running_image(images, git, container)
        return {
            "git": git,
            "drift": files.image_drift(git["image"], running) if git and running else None,
            "argo": argo,
        }


def _pick_image(
    images: list[dict], container: str | None, running: list[str] | None = None
) -> dict | None:
    """The image line a card is about: the named container's, else the line
    whose repository is one the workload actually runs — an initContainer
    (busybox fixing permissions) usually comes first in the manifest and is
    never the app — else the first."""
    if not images:
        return None
    if container:
        return next((i for i in images if i["container"] == container), None)
    running_names = {files.parse_ref(r)[0] for r in running or () if r}
    for entry in images:
        if files.parse_ref(entry["image"])[0] in running_names:
            return entry
    return images[0]


def _running_image(images: list[str], git: dict | None, container: str | None) -> str:
    """The workload's running image that corresponds to the Git line: the
    first one, or the one with the same repository name."""
    if not images:
        return ""
    if git and git["image"]:
        git_name = files.parse_ref(git["image"])[0]
        for image in images:
            if files.parse_ref(image)[0] == git_name:
                return image
    return images[0]


def _body(action_id: int | None, requested_ip: str | None, target: str) -> str:
    lines = [f"Target: {target}"]
    if action_id is not None:
        lines.append(f"Action: {action_id}")
    if requested_ip:
        lines.append(f"Requested-by: {requested_ip}")
    return "\n".join(lines)


def argo_rows(cluster_id: int) -> list[dict]:
    with session_scope() as session:
        return [
            {
                "name": a.name,
                "namespace": a.namespace,
                "path": a.path,
                "sync_status": a.sync_status,
                "health_status": a.health_status,
                "revision": a.revision,
                "target_revision": a.target_revision,
            }
            for a in session.scalars(select(K8sArgoApp).where(K8sArgoApp.cluster_id == cluster_id))
        ]


# ── module-level helpers for serializers (no app.state at hand) ───────────


def docker_card_fields(
    compose: dict | None, running_image: str, node_uuid: str | None = None
) -> dict:
    if current is None:
        return {"compose": _plain_compose(compose), "clone": None, "git": None, "drift": None}
    return current.docker_fields(compose, running_image, node_uuid)


def _plain_compose(compose: dict | None) -> dict | None:
    if not compose:
        return None
    return {
        "project": compose.get("project"),
        "service": compose.get("service"),
        "working_dir": compose.get("working_dir"),
        "file": None,
    }


def k8s_card_fields(
    cluster_id: int,
    kind: str,
    namespace: str,
    name: str,
    images: list[str],
    argo_apps: list[dict],
) -> dict:
    if current is None:
        return {"git": None, "drift": None, "argo": None}
    return current.k8s_fields(cluster_id, kind, namespace, name, images, argo_apps)


EditFactory = Callable[[], Edit]
