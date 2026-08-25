"""Where an app's declarative pieces live in the repo (docs/control-plane.md,
F12): its ConfigMap, its Secret, its ArgoCD Application file — found by
reading the manifests, never by convention alone."""

import json
import posixpath

from sqlalchemy import select

from app.actions.targets import K8sTarget
from app.config import settings
from app.db import session_scope
from app.gitops import files, sops
from app.gitops.mapping import same_repo
from app.gitops.repo import GitRepo
from app.models import Container, Node


def folder_files(repo: GitRepo, folder: str) -> list[str]:
    """Every file under an app folder, nested ones included."""
    return repo.glob(f"{folder}/**/*") if folder else []


def find_doc(
    repo: GitRepo, folder: str, kinds: set[str], name: str | None = None
) -> tuple[str, files.Doc, str] | None:
    """(file, doc, text) of the one manifest of `kinds` in `folder`;
    ValueError when several qualify."""
    found: list[tuple[str, files.Doc, str]] = []
    for rel in repo.ls(folder):
        if not rel.endswith((".yaml", ".yml")):
            continue
        try:
            text = repo.read(rel)
        except (OSError, UnicodeDecodeError):
            continue
        for doc in files.parse_manifests(text):
            if doc.kind in kinds and (name is None or doc.name == name):
                found.append((rel, doc, text))
    if not found:
        return None
    if len(found) > 1:
        labels = ", ".join(f"{f}:{d.name}" for f, d, _ in found)
        raise ValueError(f"several {'/'.join(sorted(kinds))} manifests in {folder} ({labels})")
    return found[0]


def argo_root() -> str:
    return settings.gitops_argo_layout.split("{", 1)[0].strip("/")


def find_application_file(repo: GitRepo, app_name: str, namespace: str) -> str | None:
    """The manifest declaring the ArgoCD Application `app_name`: scanned
    under the applications root, else the layout path when it exists."""
    root = argo_root()
    for rel in repo.glob(f"{root}/**/*.y*ml" if root else "**/*.y*ml"):
        try:
            text = repo.read(rel)
        except (OSError, UnicodeDecodeError):
            continue
        if any(d.kind == "Application" and d.name == app_name for d in files.parse_manifests(text)):
            return rel
    candidate = settings.gitops_argo_layout.format(namespace=namespace, app=app_name).strip("/")
    return candidate if repo.exists(candidate) else None


def app_config(facade, target: K8sTarget) -> dict:  # noqa: ANN001
    """{configmap: {file, data}, secret: {file, keys}} for the drawer."""
    from app.gitops import worker as gitops

    mapper = facade.mapper
    location = (
        mapper.k8s(target.kind, target.namespace, target.name, gitops.argo_rows(target.cluster_id))
        if mapper is not None
        else None
    )
    if location is None:
        raise LookupError(f"{target.kind}/{target.name} was not found in the GitOps repo")
    repo = facade.repo
    folder = location["path"]
    configmap = None
    secret = None
    try:
        found = find_doc(repo, folder, {"ConfigMap"})
    except ValueError:
        found = None
    if found is not None:
        rel, doc, text = found
        configmap = {
            "file": rel,
            "name": doc.name,
            "data": files.mapping_entries(text, doc, "data"),
        }
    try:
        found = find_doc(repo, folder, {"Secret"})
    except ValueError:
        found = None
    if found is not None:
        rel, doc, text = found
        secret = {"file": rel, "name": doc.name, "keys": sops.key_names(text)}
    return {"configmap": configmap, "secret": secret, "folder": folder}


def clone_root(node_uuid: str) -> str | None:
    """Where the GitOps repo is checked out on a node, from any container it
    runs out of that clone: working_dir minus the project's rel_path."""
    with session_scope() as session:
        rows = session.execute(
            select(Container.compose_json)
            .join(Node, Container.node_id == Node.id)
            .where(Node.uuid == node_uuid, Container.compose_json.is_not(None))
        ).all()
    for (raw,) in rows:
        compose = json.loads(raw) if raw else None
        if not compose or not same_repo(compose.get("remote", ""), settings.gitops_repo):
            continue
        working_dir = (compose.get("working_dir") or "").rstrip("/")
        rel_path = (compose.get("rel_path") or "").strip("/")
        if not working_dir:
            continue
        if not rel_path:
            return working_dir
        if working_dir.endswith("/" + rel_path):
            return posixpath.normpath(working_dir[: -len(rel_path)])
    return None


def app_label(path: str, fallback: str) -> str:
    return posixpath.basename(path.rstrip("/")) or fallback
