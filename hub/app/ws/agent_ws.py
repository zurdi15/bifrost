import asyncio
import contextlib
import hashlib
import itertools
import logging
import secrets
import time
from dataclasses import dataclass

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy import select

from app.bus import EventBus
from app.config import settings
from app.db import session_scope
from app.ingest import handlers
from app.ingest import images as image_changes
from app.ingest import protocol as proto
from app.metrics.store import MetricsStore
from app.models import Node, now_ts
from app.ws.registry import AgentConn, AgentRegistry

logger = logging.getLogger("bifrost.agent_ws")

router = APIRouter()

ACK_EVERY = 10
CLOCK_SKEW_TOLERANCE_S = 30
# Names the agent gives its throwaway containers (dockermon/run.go).
HELPER_PREFIX = "bifrost-helper-"

# Close codes (WebSocket application range)
WS_UNAUTHORIZED = 4401
WS_FORBIDDEN = 4403


_speedtest_ids = itertools.count(1)
speedtest_pending: dict[int, asyncio.Future] = {}


async def request_speedtest(registry: AgentRegistry, node_uuid: str) -> dict:
    """Ask the node's live agent for a speedtest and await its answer."""
    conn = registry.get(node_uuid)
    if conn is None:
        raise LookupError(node_uuid)
    request_id = next(_speedtest_ids)
    future: asyncio.Future = asyncio.get_running_loop().create_future()
    speedtest_pending[request_id] = future
    try:
        await conn.ws.send_text(proto.Speedtest(id=request_id).model_dump_json())
        return await asyncio.wait_for(future, timeout=90)
    finally:
        speedtest_pending.pop(request_id, None)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def set_node_status(bus: EventBus, node_uuid: str, status: str) -> None:
    """Persist a status change and publish it. No-op if unchanged."""
    with session_scope() as session:
        node = session.scalar(select(Node).where(Node.uuid == node_uuid))
        if node is None or node.status == status:
            return
        node.status = status
        node.last_seen = now_ts()
        name = node.name
    bus.publish("node.status", {"uuid": node_uuid, "status": status, "name": name})


def _effective_ts(agent_ts: int) -> int:
    """Trust the agent clock only within tolerance; NAS/Pi clocks drift."""
    received = now_ts()
    return agent_ts if abs(received - agent_ts) <= CLOCK_SKEW_TOLERANCE_S else received


@dataclass
class _Admission:
    outcome: str  # "forbidden" | "pending" | "online"
    node_id: int = 0
    node_uuid: str = ""
    node_name: str = ""
    previous_status: str = ""
    resume_from: int = 0


def _admit(
    fingerprint: str, token: str, hello: proto.Hello, minted_token: str | None
) -> _Admission:
    """The hello's DB side, in one session that never spans an await: the
    caller does the socket I/O once the connection is back in the pool."""
    enrolling = minted_token is not None
    with session_scope() as session:
        node = session.scalar(select(Node).where(Node.fingerprint == fingerprint))
        if node is None:
            if not enrolling:
                session.rollback()
                return _Admission("forbidden")
            node = Node(
                fingerprint=fingerprint,
                name=hello.hostname or fingerprint[:12],
                hostname=hello.hostname or None,
                kind="agent",
                status="new" if settings.auto_approve else "pending",
                approved_at=now_ts() if settings.auto_approve else None,
            )
            session.add(node)
            session.flush()
        elif not enrolling:
            if node.token_hash is None or sha256_hex(token) != node.token_hash:
                session.rollback()
                return _Admission("forbidden")

        if enrolling:
            # First contact or re-enroll after agent restart: rotate the token.
            node.token_hash = sha256_hex(minted_token)

        if node.status == "pending":
            return _Admission("pending")

        # The name follows the reported hostname unless the user renamed the
        # node (then name != last reported hostname and is left alone). This
        # also heals nodes enrolled before the agent learned to read the
        # host's hostname instead of its container id.
        if hello.hostname and hello.hostname != node.hostname:
            if node.name in (node.hostname, fingerprint[:12]):
                node.name = hello.hostname
            node.hostname = hello.hostname
        node.os = hello.os or node.os
        node.arch = hello.arch or node.arch
        node.agent_version = hello.agent_version or node.agent_version
        # Agent env is declarative config: it wins when present, and an unset
        # env leaves UI/API-set values untouched.
        if hello.ui_port:
            node.ui_port = hello.ui_port
        if hello.ui_url:
            node.url = hello.ui_url
        node.boot_ts = hello.boot_ts or node.boot_ts
        node.last_seen = now_ts()
        previous_status = node.status
        node.status = "online"
        # Same process reconnecting: resume from what we processed. Fresh
        # process (start_seq below our position): follow the agent — its
        # counter restarted and old frames are gone anyway.
        resume_from = min(node.last_seq, hello.start_seq)
        node.last_seq = resume_from
        return _Admission(
            "online",
            node_id=node.id,
            node_uuid=node.uuid,
            node_name=node.name,
            previous_status=previous_status,
            resume_from=resume_from,
        )


@router.websocket("/api/ws/agent")
async def agent_ws(ws: WebSocket) -> None:
    bus: EventBus = ws.app.state.bus
    registry: AgentRegistry = ws.app.state.agent_registry
    metrics: MetricsStore = ws.app.state.metrics

    token = (ws.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    fingerprint = ws.headers.get("x-bifrost-fingerprint", "").strip()
    if not token or not fingerprint:
        await ws.close(code=WS_UNAUTHORIZED)
        return

    await ws.accept()

    try:
        async with asyncio.timeout(10):
            hello = proto.parse_agent_message(await ws.receive_text())
    except (TimeoutError, WebSocketDisconnect):
        return
    except Exception:
        await ws.send_text(proto.ErrorMsg(code="bad_hello").model_dump_json())
        await ws.close(code=WS_FORBIDDEN)
        return

    if not isinstance(hello, proto.Hello) or hello.proto < proto.MIN_PROTO_VERSION:
        await ws.send_text(
            proto.ErrorMsg(
                code="proto_unsupported",
                msg=f"hub speaks proto >= {proto.MIN_PROTO_VERSION}; upgrade the agent image",
            ).model_dump_json()
        )
        await ws.close(code=WS_FORBIDDEN)
        return

    enrolling = secrets.compare_digest(token, settings.enroll_token)
    # First contact or re-enroll after agent restart: the token rotates.
    minted_token = secrets.token_urlsafe(32) if enrolling else None

    admission = _admit(fingerprint, token, hello, minted_token)
    if admission.outcome == "forbidden":
        await ws.close(code=WS_FORBIDDEN)
        return
    if admission.outcome == "pending":
        await ws.send_text(proto.ErrorMsg(code="pending_approval").model_dump_json())
        await ws.close(code=WS_FORBIDDEN)
        return
    node_id, node_uuid, node_name = admission.node_id, admission.node_uuid, admission.node_name
    previous_status, resume_from = admission.previous_status, admission.resume_from

    if previous_status != "online":
        bus.publish("node.status", {"uuid": node_uuid, "status": "online", "name": node_name})

    await ws.send_text(
        proto.HelloAck(
            node_uuid=node_uuid,
            agent_token=minted_token,
            config=proto.AgentConfig(
                metrics_interval_s=settings.metrics_interval_s,
                fs_interval_s=settings.fs_interval_s,
                smart_interval_s=settings.smart_interval_s,
                heartbeat_interval_s=settings.heartbeat_interval_s,
            ),
            resume_from_seq=resume_from,
        ).model_dump_json()
    )

    conn = AgentConn(
        node_id=node_id, node_uuid=node_uuid, ws=ws, last_seq=resume_from, caps=list(hello.caps)
    )
    registry.add(conn)
    logger.info("agent connected: %s (%s)", hello.hostname, node_uuid)

    unacked = 0
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = proto.parse_agent_message(raw)
            except ValidationError:
                # A malformed frame must not kill the connection: the agent
                # would resend it from its ring forever. Skip it — later acks
                # move the agent past it.
                logger.warning("skipping unparseable frame from %s: %.200s", node_uuid, raw)
                continue
            if isinstance(msg, proto.Hello):
                continue
            if isinstance(msg, proto.ActionLog):
                # Unsequenced by design (never buffered, never replayed):
                # route it before the duplicate check, which needs a seq.
                ws.app.state.agent_rpc.on_log(msg.id, msg.chunk)
                continue
            if isinstance(msg, proto.ActionBytes):
                ws.app.state.agent_rpc.on_bytes(msg.id, msg.data)
                continue

            conn.last_heartbeat = time.monotonic()
            if conn.degraded:
                conn.degraded = False
                set_node_status(bus, node_uuid, "online")

            if isinstance(msg, proto.Heartbeat):
                pass
            elif msg.seq <= conn.last_seq:
                continue  # duplicate after resume
            elif isinstance(msg, proto.Metrics):
                ts = _effective_ts(msg.ts)
                samples = [(s.name, s.value) for s in msg.samples]
                metrics.enqueue(node_id, ts, samples)
                conn.latest.update(dict(samples))
                conn.latest_ts = ts
                conn.last_seq = msg.seq
                bus.publish(
                    "metrics.live",
                    {"uuid": node_uuid, "ts": ts, "samples": dict(samples)},
                )
            elif isinstance(msg, proto.SpeedtestResult):
                conn.last_seq = msg.seq
                result = {
                    "uuid": node_uuid,
                    "latency_ms": msg.latency_ms,
                    "download_mbps": msg.download_mbps,
                    "upload_mbps": msg.upload_mbps,
                    "error": msg.error,
                }
                future = speedtest_pending.get(msg.request_id)
                if future is not None and not future.done():
                    future.set_result(result)
                bus.publish("node.speedtest", result)
            elif isinstance(msg, proto.ActionResult):
                conn.last_seq = msg.seq
                ws.app.state.agent_rpc.on_result(msg.id, msg.ok, msg.result, msg.error)
            elif isinstance(msg, proto.Fs):
                mount_events: list[tuple[str, dict]] = []
                with session_scope() as session:
                    serialized_mounts = handlers.apply_fs(
                        session, node_id, msg.mounts, mount_events
                    )
                conn.last_seq = msg.seq
                # Feed usage into history so capacity trends are queryable.
                ts = _effective_ts(msg.ts)
                fs_samples = [
                    (f"fs.{m['mountpoint']}.used_pct", m["used_pct"])
                    for m in serialized_mounts
                    if m["used_pct"] is not None and not m["stale"]
                ]
                if fs_samples:
                    metrics.enqueue(node_id, ts, fs_samples)
                bus.publish("fs.updated", {"uuid": node_uuid, "mounts": serialized_mounts})
                for topic, about in mount_events:
                    bus.publish(topic, {"uuid": node_uuid, **about})
            elif isinstance(msg, proto.Smart):
                with session_scope() as session:
                    rows = handlers.apply_smart(session, node_id, msg.disks)
                    db_node = session.get(Node, node_id)
                    node_name = db_node.name if db_node else ""
                    serialized_disks = [
                        handlers.serialize_disk(d, node_uuid, node_name) for d in rows
                    ]
                conn.last_seq = msg.seq
                # Disk temperature history (per serial).
                ts = _effective_ts(msg.ts)
                disk_samples = [
                    (f"disk.{d['serial']}.temp", d["temp_c"])
                    for d in serialized_disks
                    if d["temp_c"] is not None
                ]
                if disk_samples:
                    metrics.enqueue(node_id, ts, disk_samples)
                bus.publish("disk.updated", {"uuid": node_uuid, "disks": serialized_disks})
            elif isinstance(msg, proto.ContainersFull):
                with session_scope() as session:
                    handlers.apply_containers_full(session, node_id, msg.containers)
                    db_node = session.get(Node, node_id)
                    serialized = handlers.list_node_containers(
                        session, node_id, node_uuid, db_node.name if db_node else ""
                    )
                    deployed = image_changes.track(
                        session,
                        node_id,
                        node_uuid,
                        db_node.name if db_node else "",
                        msg.containers,
                    )
                conn.last_seq = msg.seq
                bus.publish("containers.updated", {"uuid": node_uuid, "containers": serialized})
                for change in deployed:
                    bus.publish("deploy.finished", change)
            elif isinstance(msg, proto.ContainerStats):
                with session_scope() as session:
                    handlers.apply_container_stats(session, node_id, msg.stats)
                    db_node = session.get(Node, node_id)
                    serialized = handlers.list_node_containers(
                        session, node_id, node_uuid, db_node.name if db_node else ""
                    )
                conn.last_seq = msg.seq
                bus.publish("containers.updated", {"uuid": node_uuid, "containers": serialized})
            elif isinstance(msg, proto.ContainerEvent):
                conn.last_seq = msg.seq
                # The agent's own throwaway helpers (deploys, clone checks
                # every few minutes) are not something that happened here.
                if not msg.container.name.startswith(HELPER_PREFIX):
                    bus.publish(
                        "container.event",
                        {
                            "uuid": node_uuid,
                            "action": msg.action,
                            "name": msg.container.name,
                            "image": msg.container.image,
                        },
                    )
            elif isinstance(msg, proto.K8sDetected):
                conn.last_seq = msg.seq
                from app.k8s.discovery import register_discovered_cluster

                node_address = ws.client.host if ws.client else ""
                with session_scope() as session:
                    db_node = session.get(Node, node_id)
                    if db_node is not None:
                        cluster, created = register_discovered_cluster(
                            session, db_node, msg, node_address
                        )
                        cluster_info = {
                            "id": cluster.id,
                            "name": cluster.name,
                            "distro": msg.distro,
                            "node": node_uuid,
                            "created": created,
                        }
                    else:
                        cluster_info = None
                if cluster_info:
                    bus.publish("k8s.cluster.discovered", cluster_info)
                    manager = getattr(ws.app.state, "k8s_manager", None)
                    if manager is not None:
                        manager.request_refresh()
            else:
                # fs / containers / smart / k8s_detected land in later phases;
                # advance seq so resume never replays them at us forever.
                conn.last_seq = msg.seq

            unacked += 1
            if unacked >= ACK_EVERY:
                unacked = 0
                await ws.send_text(proto.Ack(upto_seq=conn.last_seq).model_dump_json())
                with session_scope() as session:
                    db_node = session.get(Node, node_id)
                    if db_node is not None:
                        db_node.last_seq = conn.last_seq
                        db_node.last_seen = now_ts()
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("agent connection error: %s", node_uuid)
    finally:
        registry.remove(conn)
        with session_scope() as session:
            db_node = session.get(Node, node_id)
            if db_node is not None:
                db_node.last_seq = conn.last_seq
        # A reconnect may already have replaced us; only then skip the offline mark.
        if registry.get(node_uuid) is None:
            set_node_status(bus, node_uuid, "offline")
            logger.info("agent disconnected: %s", node_uuid)


async def heartbeat_monitor(app_state) -> None:  # noqa: ANN001
    """Catch half-open TCP: socket close is instant, this covers silent death.
    2 missed heartbeats → degraded, 3 → offline (socket force-closed)."""
    bus: EventBus = app_state.bus
    registry: AgentRegistry = app_state.agent_registry
    interval = settings.heartbeat_interval_s
    while True:
        await asyncio.sleep(interval / 3)
        deadline_degraded = interval * 2
        deadline_offline = interval * 3
        for conn in registry.all():
            silent_for = time.monotonic() - conn.last_heartbeat
            if silent_for > deadline_offline:
                registry.remove(conn)
                set_node_status(bus, conn.node_uuid, "offline")
                with contextlib.suppress(Exception):
                    await conn.ws.close()
            elif silent_for > deadline_degraded and not conn.degraded:
                conn.degraded = True
                set_node_status(bus, conn.node_uuid, "degraded")
