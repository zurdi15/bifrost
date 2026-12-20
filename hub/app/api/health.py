from fastapi import APIRouter

from app.config import settings

router = APIRouter()

# Raised when the app (mobile/) needs something an older hub lacks; additive changes keep it.
API_LEVEL = 1


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "version": settings.hub_version, "api": API_LEVEL}
