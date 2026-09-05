"""Operator gate for the control plane (docs/control-plane.md).

Reading stays open — the dashboard has no auth by design. Writing is a
different trust level: every mutating control endpoint requires the operator
key (X-Bifrost-Operator), unless the hub was explicitly unlocked with
BIFROST_CONTROL=open. With neither configured the control plane does not
exist and its endpoints answer 404.
"""

import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.config import settings

OPERATOR_HEADER = "x-bifrost-operator"


def client_ip(request) -> str | None:  # noqa: ANN001
    """The requester as the timeline shows it: the first X-Forwarded-For hop
    when a proxy (the gateway) is in front, else the socket peer."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None


router = APIRouter()


def operator_ok(key: str | None) -> bool:
    mode = settings.control_mode
    if mode == "open":
        return True
    if mode == "key" and key:
        return secrets.compare_digest(key, settings.operator_key)
    return False


def require_operator(request: Request) -> None:
    mode = settings.control_mode
    if mode == "off":
        raise HTTPException(status_code=404, detail="control plane disabled")
    if not operator_ok(request.headers.get(OPERATOR_HEADER)):
        raise HTTPException(status_code=403, detail="operator key required")


@router.get("/control")
def control_info() -> dict:
    # The mode, never the key: the SPA uses it to decide whether to show
    # actions at all and whether to prompt once.
    return {"mode": settings.control_mode}


@router.post("/control/verify", status_code=204, dependencies=[Depends(require_operator)])
def verify_operator() -> Response:
    return Response(status_code=204)
