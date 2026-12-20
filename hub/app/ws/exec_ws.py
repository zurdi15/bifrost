"""A terminal in the browser (docs/control-plane.md, F14): one WebSocket per
shell. Text frames carry control (the opening request, resizes, the end);
binary frames are the bytes of the session, both ways."""

import asyncio
import contextlib
import json
import logging
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.actions import exec as exec_actions
from app.actions.runner import serialize_action
from app.actions.targets import DockerTarget, K8sTarget, parse_target
from app.auth.deps import client_ip, stamp, ws_actor, ws_subprotocol
from app.config import settings
from app.db import session_scope
from app.models import Action

logger = logging.getLogger("bifrost.exec_ws")

router = APIRouter()

OPEN_TIMEOUT_S = 10.0
ATTACH_TIMEOUT_S = 30.0


def _action(action_id: int) -> dict | None:
    with session_scope() as session:
        row = session.scalar(select(Action).where(Action.id == action_id))
        return serialize_action(row) if row is not None else None


@router.websocket("/api/ws/exec")
async def exec_ws(ws: WebSocket) -> None:
    await ws.accept(subprotocol=ws_subprotocol(ws))
    try:
        async with asyncio.timeout(OPEN_TIMEOUT_S):
            first = json.loads(await ws.receive_text())
    except (TimeoutError, WebSocketDisconnect, ValueError):
        with contextlib.suppress(Exception):
            await ws.close()
        return

    async def refuse(error: str) -> None:
        await ws.send_text(json.dumps({"error": error}))
        await ws.close()

    if settings.control_mode == "off":
        await refuse("control plane disabled")
        return
    actor = await asyncio.to_thread(ws_actor, ws, first)
    if actor is None or not actor.can_operate:
        await refuse("forbidden")
        return
    try:
        target = parse_target(str(first.get("target", "")))
    except ValueError as exc:
        await refuse(str(exc))
        return
    if isinstance(target, DockerTarget):
        kind = "docker.exec"
    elif isinstance(target, K8sTarget):
        kind = "k8s.exec"
    else:
        await refuse("a terminal needs a docker or k8s target")
        return

    cmd = [str(part) for part in (first.get("cmd") or exec_actions.DEFAULT_CMD) if str(part)]
    session = exec_actions.ExecSession(
        token=uuid.uuid4().hex,
        cmd=cmd or list(exec_actions.DEFAULT_CMD),
        cols=max(int(first.get("cols") or 120), 10),
        rows=max(int(first.get("rows") or 32), 4),
        pod=str(first["pod"]) if first.get("pod") else None,
        container=str(first["container"]) if first.get("container") else None,
    )
    exec_actions.sessions[session.token] = session
    params = {
        "session": session.token,
        "cmd": session.cmd,
        "cols": session.cols,
        "rows": session.rows,
        "pod": session.pod,
        "container": session.container,
    }
    if isinstance(first.get("requested_by"), str):
        params["requested_by"] = first["requested_by"]
    params = stamp(params, actor)
    state = ws.app.state
    try:
        action = state.actions.submit(kind, str(first.get("target")), params, client_ip(ws))
    except (ValueError, LookupError, PermissionError) as exc:
        exec_actions.sessions.pop(session.token, None)
        await refuse(str(exc))
        return
    action_id = action["id"]

    # The executor attaches the session when the shell is up; a failure
    # before that (agent gone, API refused) ends the action instead.
    deadline = asyncio.get_running_loop().time() + ATTACH_TIMEOUT_S
    while not session.ready.is_set():
        if session.closed:
            row = _action(action_id)
            await refuse((row or {}).get("error") or "the shell could not be opened")
            return
        if asyncio.get_running_loop().time() > deadline:
            await state.actions.cancel(action_id)
            await refuse("the shell did not open in time")
            return
        await asyncio.sleep(0.05)
    await ws.send_text(json.dumps({"ok": True, "action": action_id}))

    async def sender() -> None:
        while True:
            item = await session.output.get()
            if item is None:
                break
            await ws.send_bytes(item)
        final = await _final(action_id)
        await ws.send_text(
            json.dumps(
                {
                    "end": True,
                    "exit_code": ((final or {}).get("result") or {}).get("exit_code", -1),
                    "error": (final or {}).get("error"),
                }
            )
        )

    async def receiver() -> None:
        while True:
            message = await ws.receive()
            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code") or 1000)
            if message.get("bytes"):
                await session.send_input(state, message["bytes"])
            elif message.get("text"):
                with contextlib.suppress(ValueError, TypeError):
                    control = json.loads(message["text"])
                    resize = control.get("resize") or {}
                    if resize:
                        await session.resize(state, int(resize["cols"]), int(resize["rows"]))

    sender_task = asyncio.create_task(sender())
    receiver_task = asyncio.create_task(receiver())
    try:
        done, _ = await asyncio.wait(
            {sender_task, receiver_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in done:
            with contextlib.suppress(WebSocketDisconnect, Exception):
                task.result()
    finally:
        if not session.closed:
            await state.actions.cancel(action_id)
        for task in (sender_task, receiver_task):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        with contextlib.suppress(Exception):
            await ws.close()


async def _final(action_id: int) -> dict | None:
    """The row once the executor has finished it (it closes the session
    just before returning, so this is a short wait)."""
    for _ in range(100):
        row = _action(action_id)
        if row is None or row["status"] not in ("queued", "running"):
            return row
        await asyncio.sleep(0.05)
    return _action(action_id)
