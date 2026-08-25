"""Executes actions: one asyncio task each, serialized per target, with a
live log buffer fanned out to WebSocket subscribers and every state change
published on the EventBus."""

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import select, update

from app.actions.targets import DockerTarget, K8sTarget, NodeTarget, Target, label_for, parse_target
from app.db import session_scope
from app.models import Action, now_ts

logger = logging.getLogger("bifrost.actions")

LOG_CAP_BYTES = 256 * 1024
TERMINAL = {"succeeded", "failed", "cancelled", "unknown"}


class ActionFailed(Exception):
    """A failure that still has something to persist as the action's result
    (a commit that landed before its deploy failed, the rollback offer)."""

    def __init__(self, message: str, result: dict | None = None) -> None:
        super().__init__(message)
        self.result = result


@dataclass
class ActionContext:
    id: int
    kind: str
    target: Target
    target_str: str
    params: dict
    state: object  # app.state
    log: Callable[[str], None]


Executor = Callable[[ActionContext], Awaitable[dict | None]]
# Raises ValueError (422), LookupError (404) or PermissionError (409) so the
# API can refuse before a row exists.
Validator = Callable[[object, Target, dict], None]


@dataclass
class ActionSpec:
    run: Executor
    validate: Validator
    timeout_s: float = 120.0
    # Actions on one target run one at a time — except the ones that hold a
    # session open (a terminal): a shell must never block a restart.
    exclusive: bool = True


@dataclass
class _Live:
    chunks: list[str] = field(default_factory=list)
    size: int = 0
    subscribers: set[asyncio.Queue] = field(default_factory=set)


def requested_by_of(params_json: str | None) -> str | None:
    """Free-text requester a client may attach (`telegram:zurdi`), shown
    next to the IP in the timeline."""
    try:
        value = json.loads(params_json or "{}").get("requested_by")
    except ValueError:
        return None
    return str(value)[:120] if isinstance(value, str) and value.strip() else None


def _event_payload(action: Action, **extra: object) -> dict:
    payload: dict = {
        "id": action.id,
        "kind": action.kind,
        "target": action.target,
        "subject": action.target,
        "name": action.label,
        "label": action.label,
        "status": action.status,
        "requested_ip": action.requested_ip,
        "requested_by": requested_by_of(action.params_json),
    }
    try:
        target = parse_target(action.target)
    except ValueError:
        target = None
    if isinstance(target, DockerTarget | NodeTarget):
        payload["node_uuid"] = target.node_uuid
    elif isinstance(target, K8sTarget):
        payload["cluster_id"] = target.cluster_id
    payload.update({k: v for k, v in extra.items() if v is not None})
    return payload


def serialize_action(action: Action, live_log_bytes: int | None = None) -> dict:
    log_bytes = live_log_bytes if live_log_bytes is not None else len(action.log or "")
    return {
        "id": action.id,
        "kind": action.kind,
        "target": action.target,
        "label": action.label,
        "params": json.loads(action.params_json or "{}"),
        "status": action.status,
        "requested_ip": action.requested_ip,
        "requested_by": requested_by_of(action.params_json),
        "created_at": action.created_at,
        "started_at": action.started_at,
        "finished_at": action.finished_at,
        "result": json.loads(action.result_json) if action.result_json else None,
        "error": action.error,
        "log_bytes": log_bytes,
    }


class ActionRunner:
    def __init__(self, app_state) -> None:  # noqa: ANN001
        self._state = app_state
        self._specs: dict[str, ActionSpec] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._live: dict[int, _Live] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def register(self, kind: str, spec: ActionSpec) -> None:
        self._specs[kind] = spec

    def kinds(self) -> list[str]:
        return sorted(self._specs)

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        # Rows a previous hub process left mid-flight: nothing to re-adopt in
        # this phase, so say so instead of showing them running forever.
        with session_scope() as session:
            session.execute(
                update(Action)
                .where(Action.status.in_(["queued", "running"]))
                .values(status="unknown", finished_at=now_ts(), error="hub restarted")
            )

    async def stop(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        for task in list(self._tasks.values()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # ── submission ─────────────────────────────────────────────────────────

    def validate(self, kind: str, target: str, params: dict) -> Target:
        spec = self._specs.get(kind)
        if spec is None:
            raise ValueError(f"unknown action kind {kind!r}")
        parsed = parse_target(target)
        spec.validate(self._state, parsed, params)
        return parsed

    def submit(self, kind: str, target: str, params: dict, requested_ip: str | None) -> dict:
        """Validate, persist as queued and schedule. Thread-safe: request
        handlers run in worker threads, the runner lives on the event loop."""
        parsed = self.validate(kind, target, params)
        with session_scope() as session:
            action = Action(
                kind=kind,
                target=target,
                label=label_for(kind, parsed, params),
                params_json=json.dumps(params),
                requested_ip=requested_ip,
            )
            session.add(action)
            session.flush()
            serialized = serialize_action(action)
            action_id = action.id
        self._live[action_id] = _Live()
        loop = self._loop
        assert loop is not None, "ActionRunner.start() must run before submit()"
        loop.call_soon_threadsafe(self._schedule, action_id)
        return serialized

    def _schedule(self, action_id: int) -> None:
        self._tasks[action_id] = asyncio.create_task(
            self._run(action_id), name=f"action-{action_id}"
        )

    async def cancel(self, action_id: int) -> bool:
        task = self._tasks.get(action_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    # ── live log ───────────────────────────────────────────────────────────

    def append_log(self, action_id: int, chunk: str) -> None:
        live = self._live.get(action_id)
        if live is None or not chunk:
            return
        if live.size < LOG_CAP_BYTES:
            live.chunks.append(chunk)
            live.size += len(chunk)
        for queue in list(live.subscribers):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(chunk)

    def subscribe(self, action_id: int) -> tuple[list[str], asyncio.Queue | None]:
        """(chunks so far, queue for the rest). Queue is None once the action
        has finished — read the persisted row instead. A None item on the
        queue marks the end."""
        live = self._live.get(action_id)
        if live is None:
            return [], None
        queue: asyncio.Queue = asyncio.Queue(maxsize=4096)
        live.subscribers.add(queue)
        return list(live.chunks), queue

    def unsubscribe(self, action_id: int, queue: asyncio.Queue) -> None:
        live = self._live.get(action_id)
        if live is not None:
            live.subscribers.discard(queue)

    def live_log(self, action_id: int) -> str | None:
        live = self._live.get(action_id)
        return "".join(live.chunks) if live is not None else None

    # ── execution ──────────────────────────────────────────────────────────

    async def _run(self, action_id: int) -> None:
        with session_scope() as session:
            action = session.get(Action, action_id)
            if action is None:
                return
            kind, target_str, params = action.kind, action.target, action.params_json
        spec = self._specs[kind]
        lock = (
            self._locks.setdefault(target_str, asyncio.Lock())
            if spec.exclusive
            else contextlib.nullcontext()
        )
        status, result, error = "failed", None, None
        try:
            async with lock:
                started = self._mark(action_id, status="running", started_at=now_ts())
                self._state.bus.publish("action.started", _event_payload(started))
                context = ActionContext(
                    id=action_id,
                    kind=kind,
                    target=parse_target(target_str),
                    target_str=target_str,
                    params=json.loads(params or "{}"),
                    state=self._state,
                    log=lambda chunk: self.append_log(action_id, chunk),
                )
                result = await asyncio.wait_for(spec.run(context), spec.timeout_s)
                status = "succeeded"
        except asyncio.CancelledError:
            status, error = "cancelled", "cancelled"
        except TimeoutError:
            error = f"timed out after {int(spec.timeout_s)}s"
        except ActionFailed as exc:
            error = str(exc)[:500] or "failed"
            result = exc.result
            logger.warning("action %s (%s) failed: %s", action_id, kind, error)
        except Exception as exc:  # noqa: BLE001 — the row carries the failure
            error = str(exc)[:500] or exc.__class__.__name__
            logger.warning("action %s (%s) failed: %s", action_id, kind, error)
        finally:
            self._finish(action_id, status, result, error)

    def _mark(self, action_id: int, **values: object) -> Action:
        with session_scope() as session:
            action = session.get(Action, action_id)
            for key, value in values.items():
                setattr(action, key, value)
            session.flush()
            session.expunge(action)
            return action

    def _finish(self, action_id: int, status: str, result: dict | None, error: str | None) -> None:
        live = self._live.pop(action_id, None)
        self._tasks.pop(action_id, None)
        log = "".join(live.chunks) if live is not None else None
        if live is not None:
            for queue in list(live.subscribers):
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(None)
        with session_scope() as session:
            action = session.get(Action, action_id)
            if action is None:
                return
            action.status = status
            action.finished_at = now_ts()
            action.result_json = json.dumps(result) if result is not None else None
            action.error = error
            action.log = log
            session.flush()
            session.expunge(action)
        duration = action.finished_at - action.started_at if action.started_at is not None else None
        topic = "action.finished" if status == "succeeded" else "action.failed"
        self._state.bus.publish(
            topic, _event_payload(action, duration_s=duration, error=error, result=result)
        )

    def adopt_result(self, rpc_id: str, ok: bool, result: dict, error: str) -> None:
        """An action_result nobody awaits: the hub restarted while the agent
        kept working. Close the row so the timeline tells the truth."""
        if not rpc_id.startswith("a-") or not rpc_id[2:].isdigit():
            return
        action_id = int(rpc_id[2:])
        with session_scope() as session:
            action = session.scalar(
                select(Action).where(
                    Action.id == action_id,
                    Action.status.not_in(["succeeded", "failed", "cancelled"]),
                )
            )
            if action is None:
                return
        self._finish(
            action_id,
            "succeeded" if ok else "failed",
            result if ok else None,
            None if ok else error or "failed",
        )
