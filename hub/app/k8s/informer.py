"""A cluster's inventory kept current by watches.

One full list per resource gives the starting point and a resourceVersion; a
streaming `?watch=true` per resource then applies each change as it happens.
What is kept is the mapped row, not the object, so an update that changes
nothing Bifrost shows (ArgoCD rewrites its Applications every few minutes)
does not count as a change.

The informer only knows about the API. When to reconcile the database, when
to relist and what a failure means is the watcher's business.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

import httpx

from app.k8s import mapper
from app.k8s.client import K8sClient

# The API server closes a quiet watch after a while; reopening it is routine.
REOPEN_PAUSE_S = 1.0

# resource name → its mapped rows; None when the cluster does not have it.
Inventory = dict[str, list[dict] | None]


@dataclass(frozen=True)
class Resource:
    path: str
    map: Callable[[dict], dict | None]
    # Missing (no CRD) or forbidden is "nothing to show", not an error.
    optional: bool = False


WORKLOAD_KINDS = ("deployment", "daemonset", "statefulset")

RESOURCES: dict[str, Resource] = {
    **{
        kind: Resource(f"/apis/apps/v1/{kind}s", partial(mapper.map_workload, kind))
        for kind in WORKLOAD_KINDS
    },
    "pods": Resource("/api/v1/pods", mapper.map_pod),
    "services": Resource("/api/v1/services", mapper.map_service),
    "ingresses": Resource("/apis/networking.k8s.io/v1/ingresses", mapper.map_ingress),
    "cronjobs": Resource("/apis/batch/v1/cronjobs", mapper.map_cronjob),
    "jobs": Resource("/apis/batch/v1/jobs", mapper.map_job_run),
    "argo": Resource("/apis/argoproj.io/v1alpha1/applications", mapper.map_argo_app, optional=True),
}


class WatchExpired(Exception):
    """The API server no longer has our resourceVersion: list again."""


class WatchDenied(Exception):
    """This token may list but not watch: poll instead."""


def _absent(resource: Resource, exc: httpx.HTTPStatusError) -> bool:
    return resource.optional and exc.response.status_code in (403, 404)


async def pull(client: K8sClient) -> Inventory:
    """Everything once, for a cluster that is polled."""
    inventory: Inventory = {}
    for name, resource in RESOURCES.items():
        try:
            items = await client.list_items(resource.path)
        except httpx.HTTPStatusError as exc:
            if not _absent(resource, exc):
                raise
            inventory[name] = None
            continue
        inventory[name] = [row for obj in items if (row := resource.map(obj)) is not None]
    return inventory


def _key(obj: dict) -> tuple[str, str]:
    meta = obj.get("metadata") or {}
    return meta.get("namespace") or "", meta.get("name") or ""


class Informer:
    def __init__(self, client: K8sClient) -> None:
        self._client = client
        self._rows: dict[str, dict[tuple[str, str], dict] | None] = {}
        self._versions: dict[str, str] = {}
        # Set whenever a watch changed a row; whoever reconciles clears it.
        self.changed = asyncio.Event()

    def inventory(self) -> Inventory:
        return {
            name: None if rows is None else list(rows.values()) for name, rows in self._rows.items()
        }

    async def relist(self) -> None:
        for name, resource in RESOURCES.items():
            try:
                listing = await self._client.get(resource.path)
            except httpx.HTTPStatusError as exc:
                if not _absent(resource, exc):
                    raise
                self._rows[name] = None
                continue
            self._versions[name] = (listing.get("metadata") or {}).get("resourceVersion") or ""
            self._rows[name] = {
                _key(obj): row
                for obj in listing.get("items") or []
                if (row := resource.map(obj)) is not None
            }

    async def run(self) -> None:
        """Watch every resource until one fails, and raise why."""
        tasks = [
            asyncio.create_task(self._watch(name), name=f"k8s-watch-{name}")
            for name, rows in self._rows.items()
            if rows is not None
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _watch(self, name: str) -> None:
        path = RESOURCES[name].path
        while True:
            try:
                async for event in self._client.watch(path, self._versions[name]):
                    self._apply(name, event)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 410:
                    raise WatchExpired(name) from exc
                if exc.response.status_code in (401, 403, 405):
                    raise WatchDenied(name) from exc
                raise
            await asyncio.sleep(REOPEN_PAUSE_S)

    def _apply(self, name: str, event: dict) -> None:
        kind, obj = event.get("type"), event.get("object") or {}
        if kind == "ERROR":
            # A Status, almost always 410 Gone. Whatever it is, a fresh list settles it.
            raise WatchExpired(f"{name}: {obj.get('message') or obj.get('code')}")
        version = (obj.get("metadata") or {}).get("resourceVersion")
        if version:
            self._versions[name] = version
        if kind == "BOOKMARK":
            return
        rows = self._rows[name]
        assert rows is not None
        key = _key(obj)
        row = None if kind == "DELETED" else RESOURCES[name].map(obj)
        if rows.get(key) == row:
            return
        if row is None:
            rows.pop(key, None)
        else:
            rows[key] = row
        self.changed.set()
