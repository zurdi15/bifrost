"""Metric thresholds (F21), CRUD like alert rules: reading follows the hub's
read gate, writes need an identity when the hub has one."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.alerts import thresholds
from app.auth.deps import require_operate_if_identity
from app.db import session_scope
from app.models import Threshold

router = APIRouter(tags=["thresholds"])

Metric = Literal["fs.used_pct", "load5_per_core", "mem.used_pct", "disk.temp_c"]


def _view(row: Threshold) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "metric": row.metric,
        "node": row.node,
        "subject": row.subject,
        "op": row.op,
        "value": row.value,
        "for_s": row.for_s,
        "severity": row.severity,
        "enabled": row.enabled,
        "created_at": row.created_at,
    }


class ThresholdIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    metric: Metric
    node: str = Field(default="*", min_length=1, max_length=64)
    subject: str = Field(default="*", min_length=1, max_length=200)
    op: Literal[">", "<"] = ">"
    value: float
    for_s: int = Field(default=0, ge=0, le=86_400)
    severity: Literal["warn", "fail"] = "warn"
    enabled: bool = True


class ThresholdPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    metric: Metric | None = None
    node: str | None = Field(default=None, min_length=1, max_length=64)
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    op: Literal[">", "<"] | None = None
    value: float | None = None
    for_s: int | None = Field(default=None, ge=0, le=86_400)
    severity: Literal["warn", "fail"] | None = None
    enabled: bool | None = None


@router.get("/thresholds")
def list_thresholds() -> list[dict]:
    with session_scope() as session:
        return [_view(r) for r in session.scalars(select(Threshold).order_by(Threshold.id))]


@router.post("/thresholds", status_code=201, dependencies=[Depends(require_operate_if_identity)])
def create_threshold(body: ThresholdIn) -> dict:
    with session_scope() as session:
        row = Threshold(**body.model_dump())
        session.add(row)
        session.flush()
        view = _view(row)
    thresholds.changed()
    return view


@router.patch("/thresholds/{threshold_id}", dependencies=[Depends(require_operate_if_identity)])
def update_threshold(threshold_id: int, body: ThresholdPatch) -> dict:
    with session_scope() as session:
        row = session.get(Threshold, threshold_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such threshold")
        for key, value in body.model_dump(exclude_unset=True).items():
            if value is None:
                raise HTTPException(status_code=422, detail=f"{key} cannot be null")
            setattr(row, key, value)
        session.flush()
        view = _view(row)
    thresholds.changed()
    return view


@router.delete(
    "/thresholds/{threshold_id}",
    status_code=204,
    dependencies=[Depends(require_operate_if_identity)],
)
def delete_threshold(threshold_id: int) -> Response:
    with session_scope() as session:
        row = session.get(Threshold, threshold_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such threshold")
        session.delete(row)
    thresholds.changed()
    return Response(status_code=204)
