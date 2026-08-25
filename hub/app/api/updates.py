"""Updates (docs/control-plane.md, F11): what the registry proposes, the
policies that shape it, and the one-commit apply."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import registry
from app.actions.runner import ActionRunner
from app.api.containers import list_containers
from app.api.k8s import k8s_services_list
from app.control import require_operator
from app.db import get_session
from app.gitops.files import parse_ref

router = APIRouter(prefix="/updates")


def _entries(session: Session) -> list[dict]:
    cards = list_containers(session) + k8s_services_list(session)
    out: list[dict] = []
    for card in cards:
        image = card.get("image") or ""
        if not image or parse_ref(image)[2]:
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
def list_updates(session: Session = Depends(get_session)) -> list[dict]:
    return _entries(session)


@router.get("/policies")
def list_policies() -> list[dict]:
    return registry.policies.all_rows()


class PolicyPut(BaseModel):
    subject: str
    track: str
    ignore_re: str | None = None


@router.put("/policy", dependencies=[Depends(require_operator)])
def put_policy(body: PolicyPut) -> dict:
    subject = body.subject.strip()
    if not subject:
        raise HTTPException(status_code=422, detail="subject is required")
    try:
        return registry.policies.put(subject, body.track, body.ignore_re)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/policy/{subject:path}", status_code=204, dependencies=[Depends(require_operator)])
def delete_policy(subject: str) -> None:
    if not registry.policies.delete(subject):
        raise HTTPException(status_code=404, detail="no policy for that subject")


@router.post("/sweep", status_code=202, dependencies=[Depends(require_operator)])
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


@router.post("/apply", status_code=202, dependencies=[Depends(require_operator)])
def apply_updates(body: ApplyBody, request: Request) -> dict:
    runner: ActionRunner = request.app.state.actions
    try:
        return runner.submit(
            "gitops.update",
            "gitops:batch",
            {"items": [item.model_dump() for item in body.items]},
            request.client.host if request.client else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
