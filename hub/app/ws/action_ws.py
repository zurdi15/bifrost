"""Live log of one action: buffered chunks first, then the rest as it runs,
then the terminal status. Reading history is open, like the timeline."""

import asyncio
import contextlib
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.actions.runner import ActionRunner, serialize_action
from app.auth.deps import socket_allowed, ws_subprotocol
from app.db import session_scope
from app.models import Action

router = APIRouter()


def _final(action_id: int) -> dict | None:
    with session_scope() as session:
        action = session.get(Action, action_id)
        if action is None:
            return None
        data = serialize_action(action)
    return {"status": data["status"], "error": data["error"], "result": data["result"]}


@router.websocket("/api/ws/actions/{action_id}")
async def action_ws(ws: WebSocket, action_id: int) -> None:
    runner: ActionRunner = ws.app.state.actions
    if not await socket_allowed(ws):
        await ws.close(code=4401)
        return
    await ws.accept(subprotocol=ws_subprotocol(ws))
    chunks, queue = runner.subscribe(action_id)
    try:
        for chunk in chunks:
            await ws.send_text(json.dumps({"log": chunk}))
        if queue is None:
            # Already finished (or never existed): replay what was persisted.
            # Read, then send: the session never spans an await.
            with session_scope() as session:
                action = session.get(Action, action_id)
                found, log = action is not None, action.log if action is not None else None
            if not found:
                await ws.send_text(json.dumps({"error": "action not found"}))
                return
            if log:
                await ws.send_text(json.dumps({"log": log}))
            final = _final(action_id)
            if final is not None:
                await ws.send_text(json.dumps(final))
            return

        async def sender() -> None:
            while True:
                chunk = await queue.get()
                if chunk is None:
                    final = _final(action_id)
                    if final is not None:
                        await ws.send_text(json.dumps(final))
                    return
                await ws.send_text(json.dumps({"log": chunk}))

        sender_task = asyncio.create_task(sender())
        receiver_task = asyncio.create_task(_drain(ws))
        done, pending = await asyncio.wait(
            {sender_task, receiver_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for task in done:
            with contextlib.suppress(WebSocketDisconnect, Exception):
                task.result()
    except WebSocketDisconnect:
        pass
    finally:
        if queue is not None:
            runner.unsubscribe(action_id, queue)
        with contextlib.suppress(Exception):
            await ws.close()


async def _drain(ws: WebSocket) -> None:
    """Consume client frames so a disconnect surfaces as an exception."""
    while True:
        await ws.receive_text()
