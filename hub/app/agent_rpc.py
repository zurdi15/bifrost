"""Hub→agent request channel for control actions (docs/control-plane.md).

Generalizes the speedtest pattern: send an `action` frame on the node's live
socket, resolve on the matching `action_result`, route `action_log` chunks to
whoever asked. Ids are opaque strings — `a-<n>` for persisted actions, `s-<n>`
for streams and queries that never touch the database.
"""

import asyncio
import base64
import binascii
import contextlib
import contextvars
import itertools
from collections.abc import Callable

from app.ingest import protocol as proto
from app.ws.registry import AgentRegistry

# How long telling an agent to stop may take before we give up on it.
CANCEL_SEND_S = 5.0

LogSink = Callable[[str], None]
BytesSink = Callable[[bytes], None]


class AgentRpc:
    def __init__(self) -> None:
        self._pending: dict[str, asyncio.Future] = {}
        self._sinks: dict[str, LogSink] = {}
        # Interactive actions (a terminal): raw output goes here, base64 off.
        self._bytes_sinks: dict[str, BytesSink] = {}
        self._ids = itertools.count(1)
        # Results for ids nobody is waiting on (hub restarted mid-action) go
        # here so the persisted action row can still be closed.
        self.on_orphan_result: Callable[[str, bool, dict, str], None] | None = None
        # Cancels in flight (see request): referenced so they are not collected mid-send.
        self._stopping: set[asyncio.Task] = set()

    def stream_id(self) -> str:
        return f"s-{next(self._ids)}"

    async def request(
        self,
        registry: AgentRegistry,
        node_uuid: str,
        id: str,  # noqa: A002 — mirrors the frame field
        kind: str,
        params: dict,
        on_log: LogSink | None = None,
        timeout: float | None = 60.0,  # noqa: ASYNC109 — None = unbounded (streams)
        on_bytes: BytesSink | None = None,
    ) -> dict:
        conn = registry.get(node_uuid)
        if conn is None:
            raise LookupError(node_uuid)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[id] = future
        if on_log is not None:
            self._sinks[id] = on_log
        if on_bytes is not None:
            self._bytes_sinks[id] = on_bytes
        try:
            await conn.ws.send_text(proto.Action(id=id, kind=kind, params=params).model_dump_json())
            try:
                ok, result, error = await asyncio.wait_for(future, timeout)
            except (TimeoutError, asyncio.CancelledError):
                # Whoever gave up (deadline or caller) — tell the agent to stop.
                self._tell_agent_to_stop(registry, node_uuid, id)
                raise
            if not ok:
                raise RuntimeError(error or "action failed")
            return result
        finally:
            self._pending.pop(id, None)
            self._sinks.pop(id, None)
            self._bytes_sinks.pop(id, None)

    def _tell_agent_to_stop(self, registry: AgentRegistry, node_uuid: str, id: str) -> None:  # noqa: A002
        """Send action_cancel from a task of its own. Awaiting it here lost it: the caller's
        cancel scope (a closed log viewer's connection) keeps re-delivering cancellation while
        it unwinds, killing the send, and the agent went on streaming for nobody. A fresh
        context keeps that scope out of the new task."""

        async def send() -> None:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(CANCEL_SEND_S):
                    await self.cancel(registry, node_uuid, id)

        task = asyncio.get_running_loop().create_task(send(), context=contextvars.Context())
        self._stopping.add(task)
        task.add_done_callback(self._stopping.discard)

    async def cancel(self, registry: AgentRegistry, node_uuid: str, id: str) -> None:  # noqa: A002
        conn = registry.get(node_uuid)
        if conn is not None:
            await conn.ws.send_text(proto.ActionCancel(id=id).model_dump_json())

    async def input(  # noqa: A003 — mirrors the frame
        self,
        registry: AgentRegistry,
        node_uuid: str,
        id: str,  # noqa: A002
        data: bytes = b"",
        resize: dict | None = None,
    ) -> None:
        """Feed an interactive action: stdin bytes and/or a terminal resize."""
        conn = registry.get(node_uuid)
        if conn is None:
            raise LookupError(node_uuid)
        frame = proto.ActionInput(
            id=id, data=base64.b64encode(data).decode() if data else "", resize=resize
        )
        await conn.ws.send_text(frame.model_dump_json())

    def on_log(self, id: str, chunk: str) -> None:  # noqa: A002
        sink = self._sinks.get(id)
        if sink is not None:
            sink(chunk)

    def on_bytes(self, id: str, data_b64: str) -> None:  # noqa: A002
        sink = self._bytes_sinks.get(id)
        if sink is None or not data_b64:
            return
        try:
            sink(base64.b64decode(data_b64))
        except (ValueError, binascii.Error):
            return

    def on_result(self, id: str, ok: bool, result: dict, error: str) -> None:  # noqa: A002
        future = self._pending.get(id)
        if future is not None and not future.done():
            future.set_result((ok, result, error))
        elif self.on_orphan_result is not None:
            self.on_orphan_result(id, ok, result, error)
