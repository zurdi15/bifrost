"""Live container logs (docs/control-plane.md). Docker targets stream through
the node's agent (a `docker.logs` action cancelled when the viewer leaves);
k8s targets through `pods/log?follow=true`. Operator-gated: logs are part of
the control plane."""

import asyncio
import contextlib
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.actions import docker as docker_actions
from app.actions.targets import DockerTarget, K8sTarget, parse_target
from app.auth.deps import ws_actor, ws_subprotocol
from app.config import settings
from app.k8s import ops

logger = logging.getLogger("bifrost.logs_ws")

router = APIRouter()

OPEN_TIMEOUT_S = 10.0


@router.websocket("/api/ws/logs")
async def logs_ws(ws: WebSocket) -> None:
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
    tail = int(first.get("tail") or 200)

    queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=4096)
    state = ws.app.state

    async def source_docker() -> str:
        assert isinstance(target, DockerTarget)
        docker_actions.require_control(state, target.node_uuid)
        container_id, _ = docker_actions.resolve_container(target)
        rpc = state.agent_rpc

        def on_log(chunk: str) -> None:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(chunk)

        await rpc.request(
            state.agent_registry,
            target.node_uuid,
            rpc.stream_id(),
            "docker.logs",
            {"container_id": container_id, "name": target.name, "tail": tail},
            on_log=on_log,
            timeout=None,
        )
        return "stream ended"

    async def source_k8s() -> str:
        assert isinstance(target, K8sTarget)
        pod = first.get("pod") or (
            target.name
            if target.kind == "pod"
            else await ops.first_pod(target.cluster_id, target.kind, target.namespace, target.name)
        )
        if not pod:
            raise LookupError("no pods for this workload")
        async for line in ops.log_lines(
            target.cluster_id,
            target.namespace,
            pod,
            first.get("container") or None,
            tail,
            bool(first.get("previous")),
            follow=True,
        ):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(line + "\n")
        return "stream ended"

    async def source() -> None:
        try:
            reason = await (source_docker() if isinstance(target, DockerTarget) else source_k8s())
        except asyncio.CancelledError:
            raise
        except (LookupError, PermissionError, ValueError) as exc:
            reason = str(exc)
        except Exception as exc:  # noqa: BLE001 — reported to the viewer
            reason = str(exc)[:200] or exc.__class__.__name__
        await queue.put(None)
        await queue.put(reason)  # type: ignore[arg-type]

    async def sender() -> None:
        await ws.send_text(json.dumps({"ok": True}))
        while True:
            item = await queue.get()
            if item is None:
                reason = await queue.get()
                await ws.send_text(json.dumps({"end": True, "reason": reason}))
                return
            await ws.send_text(json.dumps({"log": item}))

    async def receiver() -> None:
        while True:
            await ws.receive_text()

    source_task = asyncio.create_task(source())
    sender_task = asyncio.create_task(sender())
    receiver_task = asyncio.create_task(receiver())
    try:
        done, pending = await asyncio.wait(
            {sender_task, receiver_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in done:
            with contextlib.suppress(WebSocketDisconnect, Exception):
                task.result()
    finally:
        for task in (source_task, sender_task, receiver_task):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        with contextlib.suppress(Exception):
            await ws.close()
