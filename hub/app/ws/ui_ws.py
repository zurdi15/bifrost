import asyncio
import contextlib
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.auth.deps import socket_allowed, ws_subprotocol
from app.bus import EventBus

logger = logging.getLogger("bifrost.ui_ws")

router = APIRouter()

# Live metric frames are throttled per node per connection; everything else
# (status changes, events) is always forwarded immediately.
METRICS_THROTTLE_S = 5.0

TOPIC_CATEGORY = {
    "metrics.live": "metrics",
    "node.status": "nodes",
    "node.deleted": "nodes",
    "fs.updated": "nodes",
    "disk.updated": "nodes",
    "endpoint.status": "nodes",
    "endpoint.checked": "nodes",
    "containers.updated": "containers",
    "container.event": "containers",
    "k8s.cronjob.run": "k8s",
    "k8s.cluster.discovered": "k8s",
    "k8s.synced": "k8s",
    "action.started": "events",
    "action.finished": "events",
    "action.failed": "events",
    "gitops.commit": "events",
    "gitops.status": "events",
    "gitops.clone.dirty": "events",
    "gitops.clone.behind": "events",
    "gitops.clone.clean": "events",
    "k8s.argo.updated": "k8s",
    "updates.swept": "events",
    "image.update": "events",
    "backup.overdue": "events",
    "backup.recovered": "events",
    "k8s.drift.updated": "k8s",
    "k8s.stale": "events",
    "k8s.recovered": "events",
    "k8s.workload.failing": "events",
    "k8s.workload.recovered": "events",
    "deploy.started": "events",
    "deploy.finished": "events",
    "deploy.synced": "events",
    "deploy.failed": "events",
    "hub.upgraded": "events",
    "notify.created": "notify",
    "notify.read": "notify",
}


@router.websocket("/api/ws/ui")
async def ui_ws(ws: WebSocket) -> None:
    bus: EventBus = ws.app.state.bus
    if not await socket_allowed(ws):
        await ws.close(code=4401)  # before accept: the handshake gets a 403
        return
    await ws.accept(subprotocol=ws_subprotocol(ws))

    subscriptions: set[str] = {"metrics", "nodes", "containers", "k8s", "events", "notify"}
    queue = bus.subscribe()
    last_metric_sent: dict[str, float] = {}

    async def sender() -> None:
        while True:
            event = await queue.get()
            category = TOPIC_CATEGORY.get(event.topic, "events")
            if category not in subscriptions:
                continue
            if event.topic == "metrics.live":
                node_uuid = event.data.get("uuid", "")
                now = time.monotonic()
                if now - last_metric_sent.get(node_uuid, 0.0) < METRICS_THROTTLE_S:
                    continue
                last_metric_sent[node_uuid] = now
            await ws.send_text(
                json.dumps({"seq": event.seq, "topic": event.topic, "data": event.data})
            )

    async def receiver() -> None:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(msg.get("sub"), list):
                subscriptions.clear()
                subscriptions.update(str(s) for s in msg["sub"])
            if msg.get("ping"):
                await ws.send_text(json.dumps({"pong": True, "seq": bus.seq}))

    # Whichever side notices the client is gone first ends the connection.
    tasks = {asyncio.create_task(sender()), asyncio.create_task(receiver())}
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            error = task.exception()
            if error is not None and not isinstance(error, WebSocketDisconnect):
                logger.error("ui connection error", exc_info=error)
    finally:
        # First of all: a queue left behind is filled by every event for good.
        bus.unsubscribe(queue)
        for task in tasks:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        with contextlib.suppress(Exception):
            await ws.close()
