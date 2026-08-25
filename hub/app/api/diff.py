"""Live vs Git for Kubernetes objects: the unified diff between a manifest in
the GitOps repo and what the cluster runs (normalized), and the live object
as YAML. Reading the diff is open like the rest of the inventory; the raw
YAML is operator-gated — it can carry more than the dashboard shows."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException

from app.control import require_operator
from app.k8s import live

router = APIRouter()

FETCH_TIMEOUT_S = 15.0


def _target(target: str) -> live.LiveTarget:
    try:
        return live.parse_target(target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/gitops/diff")
async def gitops_diff(target: str) -> dict:
    parsed = _target(target)
    try:
        return await asyncio.wait_for(live.diff_for(parsed), FETCH_TIMEOUT_S)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="the cluster did not answer in time") from exc
    except Exception as exc:  # noqa: BLE001 — the cluster's error, reported as such
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc


@router.get("/k8s/yaml", dependencies=[Depends(require_operator)])
async def k8s_yaml(target: str) -> dict:
    parsed = _target(target)
    try:
        obj = await asyncio.wait_for(
            live.live_object(parsed.cluster_id, parsed.kind, parsed.namespace, parsed.name),
            FETCH_TIMEOUT_S,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="the cluster did not answer in time") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {
        "kind": parsed.kind,
        "namespace": parsed.namespace,
        "name": parsed.name,
        "yaml": live.to_yaml(live.neat(obj)),
    }
