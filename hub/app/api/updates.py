"""Updates (docs/control-plane.md, F11): what the registry proposes, the
policies that shape it, and the one-commit apply."""

import asyncio
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import registry
from app.actions.runner import ActionRunner
from app.api.containers import list_containers
from app.api.k8s import k8s_services_list
from app.auth.deps import Actor, client_ip, require_operate, stamp
from app.db import session_scope
from app.gitops.files import parse_ref

router = APIRouter(prefix="/updates")

LISTING_TTL_S = 5.0
_listing_lock = threading.Lock()
_listing_cache: dict = {"key": None, "expires": 0.0, "rows": []}


def _entries(session: Session) -> list[dict]:
    cards = list_containers(session) + k8s_services_list(session)
    out: list[dict] = []
    for card in cards:
        image = card.get("image") or ""
        if not image or parse_ref(image)[2] or card.get("supervised"):
            continue
        target = (
            card["id"]
            if card.get("source") == "k8s"
            else f"docker:{card['node_uuid']}:{card['name']}"
        )
        policy = registry.policies.resolve(target)
        out.append(
            {
                "target": target,
                "name": card.get("meta", {}).get("name") or card["name"],
                "node_name": card.get("node_name"),
                "source": card.get("source"),
                "image": image,
                "current": parse_ref(image)[1] or "latest",
                "image_digest": card.get("image_digest"),
                "candidates": registry.candidates_for(image, target, card.get("image_digest")),
                "update": card.get("update"),
                "update_kind": card.get("update_kind"),
                "policy": policy,
                "git": card.get("git") is not None,
                "checked_at": registry.sweep.checked_at(image),
            }
        )
    return out


@router.get("")
def list_updates(request: Request) -> list[dict]:
    """Single-flight: every open dashboard asks at once when a sweep announces,
    so concurrent callers share one computation and one DB connection."""
    bus = request.app.state.bus
    with _listing_lock:
        key = (bus, bus.seq)
        if _listing_cache["key"] != key or time.monotonic() >= _listing_cache["expires"]:
            with session_scope() as session:
                rows = _entries(session)
            _listing_cache.update(key=key, rows=rows, expires=time.monotonic() + LISTING_TTL_S)
        return _listing_cache["rows"]


def _forget_listing() -> None:
    with _listing_lock:
        _listing_cache["key"] = None


@router.get("/policies")
def list_policies() -> list[dict]:
    return registry.policies.all_rows()


class PolicyPut(BaseModel):
    subject: str
    track: str
    ignore_re: str | None = None


@router.put("/policy", dependencies=[Depends(require_operate)])
def put_policy(body: PolicyPut) -> dict:
    subject = body.subject.strip()
    if not subject:
        raise HTTPException(status_code=422, detail="subject is required")
    try:
        policy = registry.policies.put(subject, body.track, body.ignore_re)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _forget_listing()
    return policy


@router.delete("/policy/{subject:path}", status_code=204, dependencies=[Depends(require_operate)])
def delete_policy(subject: str) -> None:
    if not registry.policies.delete(subject):
        raise HTTPException(status_code=404, detail="no policy for that subject")
    _forget_listing()


@router.post("/sweep", status_code=202, dependencies=[Depends(require_operate)])
async def sweep_now(request: Request) -> dict:
    if registry.sweep.sweeping():
        return {"started": False, "running": True}
    task = asyncio.create_task(registry.sweep.sweep_once(request.app.state.bus), name="sweep")
    request.app.state.sweep_task = task
    return {"started": True, "running": True}


class ApplyItem(BaseModel):
    target: str
    image: str


class ApplyBody(BaseModel):
    items: list[ApplyItem]


@router.post("/apply", status_code=202)
def apply_updates(
    body: ApplyBody, request: Request, actor: Actor = Depends(require_operate)
) -> dict:
    runner: ActionRunner = request.app.state.actions
    try:
        return runner.submit(
            "gitops.update",
            "gitops:batch",
            stamp({"items": [item.model_dump() for item in body.items]}, actor),
            client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
