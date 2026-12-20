"""Machine tokens (F17): service tokens for bots and scripts that operate,
producer tokens for things that only send notifications (F18). Device
tokens are born from the app's login and listed here too, to revoke them."""

import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.credentials import TOKEN_PREFIX, mint_token, serialize_token
from app.auth.deps import Actor, require_operate
from app.db import session_scope
from app.models import MachineToken

router = APIRouter()


class TokenCreate(BaseModel):
    kind: Literal["service", "producer"]
    name: str = Field(min_length=1, max_length=80)
    scopes: list[Literal["operate", "notify"]] | None = None


class TokenPatch(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.get("/tokens")
def list_tokens(kind: str | None = None, _: Actor = Depends(require_operate)) -> list[dict]:
    if kind is not None and kind not in TOKEN_PREFIX:
        raise HTTPException(status_code=422, detail=f"kind must be one of {list(TOKEN_PREFIX)}")
    with session_scope() as session:
        stmt = select(MachineToken).order_by(MachineToken.id.desc())
        if kind is not None:
            stmt = stmt.where(MachineToken.kind == kind)
        return [serialize_token(row) for row in session.scalars(stmt)]


@router.post("/tokens", status_code=201)
def create_token(body: TokenCreate, actor: Actor = Depends(require_operate)) -> dict:
    """The token is in this answer and nowhere else, ever."""
    with session_scope() as session:
        try:
            row, token = mint_token(
                session,
                kind=body.kind,
                name=body.name.strip(),
                scopes=body.scopes,
                created_by=actor.label,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {**serialize_token(row), "token": token}


def _get(session, token_id: int) -> MachineToken:  # noqa: ANN001
    row = session.get(MachineToken, token_id)
    if row is None:
        raise HTTPException(status_code=404, detail="token not found")
    return row


@router.patch("/tokens/{token_id}")
def rename_token(token_id: int, body: TokenPatch, _: Actor = Depends(require_operate)) -> dict:
    with session_scope() as session:
        row = _get(session, token_id)
        row.name = body.name.strip()
        return serialize_token(row)


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(token_id: int, _: Actor = Depends(require_operate)) -> Response:
    with session_scope() as session:
        row = _get(session, token_id)
        row.revoked_at = row.revoked_at or int(time.time())
    return Response(status_code=204)
