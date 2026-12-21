"""Clone health (docs/control-plane.md, F13): the hub asks every node that
runs compose projects out of the GitOps repo whether its clone is dirty or
behind — the "pigateway has hand edits" signal the August outage lacked.
Answers live in memory; only transitions become events.

Several compose projects can live in one clone (docker/bifrost, docker/alloy…
of the same checkout): the clone is asked once and announced once, under its
root, and every project in it gets the answer for its card."""

import asyncio
import contextlib
import json
import logging
import time

from sqlalchemy import select

from app.config import settings
from app.db import session_scope
from app.gitops.mapping import same_repo
from app.models import Container, Node

logger = logging.getLogger("bifrost.gitops.clones")

CONTROL_CAP = "docker.control"
STARTUP_DELAY_S = 30.0
REQUEST_TIMEOUT_S = 30.0
PER_NODE_IN_FLIGHT = 2

current: "CloneHealth | None" = None


def clone_root(working_dir: str, rel_path: str) -> str:
    """The clone's root on the host: working_dir without its path inside the
    clone (the agent reports both). working_dir itself when they disagree."""
    rel = rel_path.strip("/")
    if not rel:
        return working_dir.rstrip("/") or working_dir
    head, sep, tail = working_dir.rstrip("/").rpartition("/" + rel)
    return (head or "/") if sep and not tail else working_dir


def tracked_projects() -> list[dict]:
    """One entry per (node, working_dir) whose clone is the GitOps repo."""
    with session_scope() as session:
        rows = session.execute(
            select(Node.uuid, Node.name, Container.compose_json)
            .join(Node, Container.node_id == Node.id)
            .where(Container.compose_json.is_not(None))
            .order_by(Node.name, Container.name)
        ).all()
    seen: dict[tuple[str, str], dict] = {}
    for uuid, name, raw in rows:
        compose = json.loads(raw) if raw else None
        if not compose or not same_repo(compose.get("remote", ""), settings.gitops_repo):
            continue
        working_dir = compose.get("working_dir") or ""
        if not working_dir or (uuid, working_dir) in seen:
            continue
        seen[(uuid, working_dir)] = {
            "node_uuid": uuid,
            "node_name": name,
            "project": compose.get("project"),
            "working_dir": working_dir,
            "root": clone_root(working_dir, compose.get("rel_path") or ""),
            "head": compose.get("head") or None,
            "branch": compose.get("branch") or None,
        }
    return list(seen.values())


def classify(entry: dict) -> str | None:
    """dirty | behind | clean, None while the answer is unknown."""
    if entry.get("dirty") is None:
        return None
    if entry["dirty"]:
        return "dirty"
    if (entry.get("behind") or 0) > 0:
        return "behind"
    return "clean"


class CloneHealth:
    def __init__(self, app_state) -> None:  # noqa: ANN001
        self._state = app_state
        # Per (node, working_dir): what each project's card shows.
        self.cache: dict[tuple[str, str], dict] = {}
        # Per (node, clone root): the last state announced for the clone.
        self._announced: dict[tuple[str, str], str | None] = {}
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="gitops-clones")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _loop(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_S)
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("clone health poll failed")
            await asyncio.sleep(max(settings.gitops_fetch_interval_s, 15))

    async def poll_once(self) -> None:
        if not settings.gitops_repo:
            return
        by_node: dict[str, dict[str, list[dict]]] = {}
        for project in tracked_projects():
            clones = by_node.setdefault(project["node_uuid"], {})
            clones.setdefault(project["root"], []).append(project)
        await asyncio.gather(*(self._poll_node(uuid, clones) for uuid, clones in by_node.items()))

    async def _poll_node(self, node_uuid: str, clones: dict[str, list[dict]]) -> None:
        conn = self._state.agent_registry.get(node_uuid)
        if conn is None or CONTROL_CAP not in conn.caps:
            return
        gate = asyncio.Semaphore(PER_NODE_IN_FLIGHT)

        async def one(projects: list[dict]) -> None:
            async with gate:
                await self._poll_clone(projects)

        await asyncio.gather(*(one(projects) for projects in clones.values()))

    async def _poll_clone(self, projects: list[dict]) -> None:
        """Ask the clone once (from its first project's directory: git answers
        for the whole checkout) and give every project in it the answer."""
        from app.gitops import worker as gitops

        item = projects[0]
        rpc = self._state.agent_rpc
        entry = {
            **item,
            "dirty": None,
            "changes": 0,
            "behind": None,
            "checked_at": int(time.time()),
            "error": None,
        }
        try:
            result = await rpc.request(
                self._state.agent_registry,
                item["node_uuid"],
                rpc.stream_id(),
                "host.repo",
                {"working_dir": item["working_dir"]},
                timeout=REQUEST_TIMEOUT_S,
            )
            entry["dirty"] = bool(result.get("dirty"))
            entry["changes"] = len(result.get("changes") or [])
            entry["head"] = result.get("head") or entry["head"]
            entry["branch"] = result.get("branch") or entry["branch"]
        except (LookupError, TimeoutError, RuntimeError) as exc:
            entry["error"] = str(exc)[:200] or exc.__class__.__name__
        repo = gitops.current.repo if gitops.current is not None else None
        entry["behind"] = repo.behind(entry["head"]) if repo is not None else None
        for project in projects:
            self.cache[(project["node_uuid"], project["working_dir"])] = {
                **entry,
                **project,
                "head": entry["head"],
                "branch": entry["branch"],
            }
        self._announce(projects, entry)

    def _announce(self, projects: list[dict], entry: dict) -> None:
        key = (entry["node_uuid"], entry["root"])
        after = classify(entry)
        before = self._announced.get(key)
        if after is None or after == before:
            return
        self._announced[key] = after
        # The first sight of a healthy clone is not news.
        if before is None and after == "clean":
            return
        names = sorted({p["project"] for p in projects if p.get("project")})
        self._state.bus.publish(
            f"gitops.clone.{after}",
            {
                "uuid": entry["node_uuid"],
                "node_name": entry["node_name"],
                "project": ", ".join(names) or None,
                "projects": names,
                "working_dir": entry["root"],
                "behind": entry["behind"],
                "changes": entry["changes"],
            },
        )

    def for_card(self, node_uuid: str, working_dir: str | None) -> dict:
        entry = self.cache.get((node_uuid, working_dir or ""))
        if entry is None:
            return {"dirty": None, "changes": None, "checked_at": None}
        return {
            "dirty": entry["dirty"],
            "changes": entry["changes"],
            "checked_at": entry["checked_at"],
        }

    def list(self) -> list[dict]:
        return [
            {
                "node_uuid": e["node_uuid"],
                "node_name": e["node_name"],
                "project": e["project"],
                "working_dir": e["working_dir"],
                "head": e["head"],
                "branch": e["branch"],
                "behind": e["behind"],
                "dirty": e["dirty"],
                "changes": e["changes"],
                "checked_at": e["checked_at"],
                "error": e["error"],
            }
            for e in sorted(self.cache.values(), key=lambda e: (e["node_name"], e["working_dir"]))
        ]
