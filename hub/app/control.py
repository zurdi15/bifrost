"""The control mode, as the SPA sees it (docs/control-plane.md).

The gate itself lives in app/auth/deps.py (F17): reading stays open, writing
needs an identity that may operate.
"""

from fastapi import APIRouter, Depends, Response

from app.auth.deps import read_open, require_operate
from app.config import settings

router = APIRouter()


@router.get("/control")
def control_info() -> dict:
    # The mode, never a secret: the SPA uses it to decide whether to show
    # actions at all, and how to ask for an identity (key prompt or login).
    mode = settings.control_mode
    return {
        "mode": mode,
        "login_url": "/api/v1/auth/oidc/login" if mode == "oidc" else None,
        # False → the SPA shows its login screen before anything else.
        "read_open": read_open(),
    }


@router.post("/control/verify", status_code=204, dependencies=[Depends(require_operate)])
def verify_operator() -> Response:
    return Response(status_code=204)
