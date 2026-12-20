"""Control-plane GitOps API (docs/control-plane.md, F10): repo status, the
commit ledger, a service's Git location and drift, read-only file access and
per-path history."""

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.actions.targets import DockerTarget, K8sTarget, parse_target
from app.auth.deps import Actor, client_ip, require_operate, stamp
from app.db import get_session
from app.gitops import clones, files, scaffold
from app.gitops import worker as gitops
from app.gitops.declarative import app_config
from app.models import Container, GitopsCommit, Node

router = APIRouter(prefix="/gitops")


def _facade(request: Request) -> gitops.Gitops:
    facade = getattr(request.app.state, "gitops", None)
    if facade is None or not facade.configured:
        raise HTTPException(status_code=404, detail="no GitOps repo configured")
    return facade


@router.get("")
def gitops_status(request: Request) -> dict:
    facade = getattr(request.app.state, "gitops", None)
    if facade is None:
        return {"configured": False}
    return facade.status()


@router.get("/commits")
def list_commits(
    session: Session = Depends(get_session),
    target: str | None = None,
    limit: int = 50,
) -> list[dict]:
    stmt = select(GitopsCommit).order_by(GitopsCommit.id.desc()).limit(min(max(limit, 1), 500))
    if target is not None:
        stmt = stmt.where(GitopsCommit.target == target)
    return [
        {
            "id": c.id,
            "sha": c.sha,
            "message": c.message,
            "kind": c.kind,
            "target": c.target,
            "files": json.loads(c.files_json or "[]"),
            "action_id": c.action_id,
            "created_at": c.created_at,
            "reverted_by": c.reverted_by,
        }
        for c in session.scalars(stmt)
    ]


def _docker_location(facade: gitops.Gitops, target: DockerTarget, session: Session) -> dict | None:
    row = session.execute(
        select(Container.compose_json)
        .join(Node, Container.node_id == Node.id)
        .where(Node.uuid == target.node_uuid, Container.name == target.name)
    ).first()
    compose = json.loads(row[0]) if row and row[0] else None
    return facade.mapper.docker(compose) if facade.mapper and compose else None


@router.get("/service")
def service_gitops(target: str, request: Request, session: Session = Depends(get_session)) -> dict:
    facade = _facade(request)
    parsed = parse_target(target)
    location: dict | None
    if isinstance(parsed, DockerTarget):
        location = _docker_location(facade, parsed, session)
    elif isinstance(parsed, K8sTarget):
        location = facade.mapper.k8s(
            parsed.kind, parsed.namespace, parsed.name, gitops.argo_rows(parsed.cluster_id)
        )
    else:
        raise HTTPException(status_code=422, detail="target has no GitOps location")
    if location is None or not location.get("file"):
        return {"git": None, "files": [], "images": []}
    repo = facade.repo
    folder = location.get("path") or ""
    listing = [{"path": p, "size": repo.resolve(p).stat().st_size} for p in repo.ls(folder)]
    try:
        images = files.find_images(
            repo.read(location["file"]),
            "compose" if isinstance(parsed, DockerTarget) else "k8s",
        )
    except (OSError, UnicodeDecodeError, ValueError):
        images = []
    return {
        "git": {
            "path": location.get("path"),
            "file": location.get("file"),
            "argo": location.get("argo"),
        },
        "files": listing,
        "images": [{"file": location["file"], **i} for i in images],
    }


async def _latest_sha(facade: gitops.Gitops, path: str) -> str | None:
    async with facade.lock:
        entries = await facade.repo.log(path, 1)
    return entries[0]["sha"] if entries else None


@router.get("/file", dependencies=[Depends(require_operate)])
async def gitops_file(path: str, request: Request) -> PlainTextResponse:
    """A repo file as text; X-Bifrost-Base-Sha names the commit it is at, so
    an editor can detect a stale base when it writes back."""
    facade = _facade(request)
    try:
        resolved = facade.repo.resolve(path)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    try:
        content = resolved.read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"cannot read file: {exc}") from exc
    sha = await _latest_sha(facade, path)
    return PlainTextResponse(content, headers={"X-Bifrost-Base-Sha": sha or ""})


class FileEdit(BaseModel):
    path: str
    content: str
    message: str | None = None
    base_sha: str | None = None
    requested_by: str | None = None


@router.put("/file", status_code=202)
async def put_gitops_file(
    body: FileEdit, request: Request, actor: Actor = Depends(require_operate)
) -> JSONResponse:
    """The config editor's write: an action `gitops.file.set` on the file's
    owner. A base that is no longer the file's latest commit → 409 with the
    current content, never a silent overwrite."""
    from app.actions import fileedit

    facade = _facade(request)
    path = body.path.strip("/")
    try:
        resolved = facade.repo.resolve(path)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    latest = await _latest_sha(facade, path)
    if body.base_sha and latest and not latest.startswith(body.base_sha):
        current = resolved.read_text() if resolved.is_file() else ""
        return JSONResponse(
            status_code=409,
            content={
                "detail": "the file changed in Git since it was loaded",
                "current": current,
                "sha": latest,
            },
        )
    target = fileedit.owner_target(request.app.state, facade, path)
    params: dict = {"path": path, "content": body.content}
    if body.message:
        params["message"] = body.message
    if body.base_sha:
        params["base_sha"] = body.base_sha
    if body.requested_by:
        params["requested_by"] = body.requested_by
    try:
        action = request.app.state.actions.submit(
            "gitops.file.set", target, stamp(params, actor), client_ip(request)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse(status_code=202, content=action)


@router.get("/clones")
def gitops_clones() -> list[dict]:
    """Every compose clone of the GitOps repo the nodes run, as the nodes
    last reported it (F13)."""
    return clones.current.list() if clones.current is not None else []


@router.get("/history")
async def gitops_history(path: str, request: Request, limit: int = 20) -> list[dict]:
    facade = _facade(request)
    try:
        facade.repo.resolve(path)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    async with facade.lock:
        return await facade.repo.log(path, min(max(limit, 1), 200))


@router.post("/scaffold/preview", dependencies=[Depends(require_operate)])
def scaffold_preview(body: dict, request: Request) -> dict:
    """The files a new service would add to the repo, before any commit."""
    facade = _facade(request)
    try:
        rendered = scaffold.preview(facade.repo, body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"files": rendered["files"], "warnings": rendered["warnings"]}


@router.get("/config")
def gitops_config(target: str, request: Request) -> dict:
    """The app's ConfigMap data and Secret key names (values never leave
    the repo encrypted)."""
    facade = _facade(request)
    parsed = parse_target(target)
    if not isinstance(parsed, K8sTarget):
        return {"configmap": None, "secret": None}
    try:
        return app_config(facade, parsed)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
