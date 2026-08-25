"""Where a dashboard service lives in the GitOps repo.

Docker: the agent reports the compose project and its enclosing clone, so a
container maps to a compose file with zero configuration — as long as that
clone is the configured repo. Kubernetes: the ArgoCD Application whose path
holds the manifest, else a scan of the manifests, else the layout template.
Results are memoized per repo head; a fetch that moves HEAD drops them."""

import os
import posixpath
import re
from dataclasses import dataclass, field

from app.config import settings
from app.gitops import files
from app.gitops.repo import GitRepo

SCP_LIKE = re.compile(r"^([^/@:]+@)?([^/:]+):(?!//)(.+)$")


def normalize_remote(url: str) -> str:
    """Comparable form of a remote: no scheme, no user/token, no `.git`,
    `host:path` and `host/path` alike, lower-case."""
    url = (url or "").strip()
    if not url:
        return ""
    match = SCP_LIKE.match(url)
    if match:
        url = f"{match.group(2)}/{match.group(3)}"
    else:
        url = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url, flags=re.IGNORECASE)
        if "@" in url.split("/", 1)[0]:
            url = url.split("@", 1)[1]
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    return url.rstrip("/").lower()


def same_repo(a: str, b: str) -> bool:
    return bool(a and b) and normalize_remote(a) == normalize_remote(b)


def redact_url(url: str) -> str:
    """The repo URL without credentials, for the API."""
    return re.sub(r"^([a-z][a-z0-9+.-]*://)[^/@]+@", r"\1", url or "", flags=re.IGNORECASE)


def _join(rel_path: str, tail: str) -> str:
    rel_path = (rel_path or "").strip("/")
    tail = tail.strip("/")
    if rel_path in ("", "."):
        return tail
    return posixpath.normpath(f"{rel_path}/{tail}")


@dataclass
class ManifestIndex:
    """(kind, name) → candidate manifests across the repo, built once per head."""

    entries: dict[tuple[str, str], list[dict]] = field(default_factory=dict)

    @classmethod
    def build(cls, repo: GitRepo, root: str) -> "ManifestIndex":
        index = cls()
        pattern = f"{root}/**/*.y*ml" if root else "**/*.y*ml"
        for rel in repo.glob(pattern):
            try:
                text = repo.read(rel)
            except (OSError, UnicodeDecodeError):
                continue
            for doc in files.parse_manifests(text):
                if doc.kind not in files.WORKLOAD_KINDS or not doc.name:
                    continue
                index.entries.setdefault((doc.kind.lower(), doc.name), []).append(
                    {
                        "file": rel,
                        "path": posixpath.dirname(rel),
                        "namespace": doc.namespace,
                        "images": doc.images,
                    }
                )
        return index

    def find(self, kind: str, namespace: str, name: str, folders: set[str]) -> dict | None:
        """Best candidate: inside an ArgoCD app folder first, then the doc
        that names the namespace, then the folder path mentioning it."""
        candidates = self.entries.get((kind.lower(), name), [])
        if not candidates:
            return None

        def rank(entry: dict) -> tuple[int, int, int]:
            in_argo = any(entry["path"] == f or entry["path"].startswith(f + "/") for f in folders)
            return (
                0 if in_argo else 1,
                0 if entry["namespace"] == namespace else 1,
                0 if f"/{namespace}/" in f"/{entry['path']}/" else 1,
            )

        return sorted(candidates, key=rank)[0]


class Mapper:
    def __init__(self, repo: GitRepo) -> None:
        self.repo = repo
        self._head: str | None = None
        self._index: ManifestIndex | None = None
        self._cache: dict[tuple, dict | None] = {}

    def _fresh(self) -> None:
        head = self.repo.head_cached
        if head != self._head:
            self._head = head
            self._index = None
            self._cache.clear()

    def invalidate(self) -> None:
        self._head = None
        self._index = None
        self._cache.clear()

    @property
    def index(self) -> ManifestIndex:
        self._fresh()
        if self._index is None:
            root = settings.gitops_k8s_layout.split("{", 1)[0].strip("/")
            self._index = ManifestIndex.build(self.repo, root)
        return self._index

    # ── docker ────────────────────────────────────────────────────────────

    def docker(self, compose: dict | None) -> dict | None:
        """{path, file, service, image, line} for a compose container whose
        clone is the configured repo; None otherwise."""
        if not compose or not same_repo(compose.get("remote", ""), settings.gitops_repo):
            return None
        self._fresh()
        key = ("docker", compose.get("rel_path"), compose.get("service"), *compose["config_files"])
        if key in self._cache:
            return self._cache[key]
        result = self._locate_docker(compose)
        self._cache[key] = result
        return result

    def _locate_docker(self, compose: dict) -> dict | None:
        working_dir = compose.get("working_dir") or ""
        service = compose.get("service") or ""
        fallback: dict | None = None
        for config_file in compose.get("config_files") or []:
            rel = _join(compose.get("rel_path", ""), os.path.relpath(config_file, working_dir))
            if not self.repo.exists(rel):
                continue
            try:
                images = files.find_images(self.repo.read(rel), "compose")
            except (OSError, UnicodeDecodeError):
                continue
            entry = next((i for i in images if i["container"] == service), None)
            location = {
                "path": _join(compose.get("rel_path", ""), ""),
                "file": rel,
                "service": service,
                "image": entry["image"] if entry else None,
                "line": entry["line"] if entry else None,
            }
            if entry:
                return location
            fallback = fallback or location
        return fallback

    # ── kubernetes ────────────────────────────────────────────────────────

    def k8s(self, kind: str, namespace: str, name: str, argo_apps: list[dict]) -> dict | None:
        """{path, file, argo, images} — argo_apps are the cluster's rows as
        {name, path}."""
        self._fresh()
        key = ("k8s", kind, namespace, name, tuple(sorted(a["path"] or "" for a in argo_apps)))
        if key in self._cache:
            return self._cache[key]
        result = self._locate_k8s(kind, namespace, name, argo_apps)
        self._cache[key] = result
        return result

    def _locate_k8s(
        self, kind: str, namespace: str, name: str, argo_apps: list[dict]
    ) -> dict | None:
        folders = {(a["path"] or "").strip("/") for a in argo_apps if a.get("path")}
        by_folder = {(a["path"] or "").strip("/"): a["name"] for a in argo_apps if a.get("path")}
        entry = self.index.find(kind, namespace, name, folders)
        if entry is not None:
            argo = next(
                (
                    app
                    for folder, app in by_folder.items()
                    if entry["path"] == folder or entry["path"].startswith(folder + "/")
                ),
                None,
            )
            return {
                "path": entry["path"],
                "file": entry["file"],
                "argo": argo,
                "images": entry["images"],
            }
        path = settings.gitops_k8s_layout.format(namespace=namespace, app=name).strip("/")
        if self.repo.exists(path):
            return {"path": path, "file": None, "argo": by_folder.get(path), "images": []}
        return None
