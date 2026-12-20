"""Metric thresholds (F21): what a deployment's own bot used to watch.

A bus subscriber keeps the latest readings — from metrics.live, fs.updated
and disk.updated, never from metrics.db — and per (threshold, node, subject)
tracks how long the value has been past the line. After `for_s` it publishes
metric.threshold.breached; once back past the line by 5 % (hysteresis, so a
value hovering at the edge does not flap) it publishes .recovered.
"""

import asyncio
import logging
from dataclasses import dataclass

from sqlalchemy import select

from app.bus import Event, EventBus
from app.db import session_scope
from app.models import Threshold

logger = logging.getLogger("bifrost.thresholds")

METRICS = ("fs.used_pct", "load5_per_core", "mem.used_pct", "disk.temp_c")
UNITS = {"fs.used_pct": "%", "mem.used_pct": "%", "disk.temp_c": " °C", "load5_per_core": ""}
HYSTERESIS = 0.05

# Bumped by the API on every change: the watcher reloads its rules when it
# sees a new value (same process, no event needed).
version = 0


def changed() -> None:
    global version
    version += 1


@dataclass(frozen=True)
class Reading:
    metric: str
    uuid: str
    subject: str  # "" for whole-node metrics
    value: float


def readings_of(event: Event) -> list[Reading]:
    data = event.data
    uuid = data.get("uuid")
    if not uuid:
        return []
    out: list[Reading] = []
    if event.topic == "metrics.live":
        samples = data.get("samples") or {}
        if isinstance(samples.get("mem.pct"), int | float):
            out.append(Reading("mem.used_pct", uuid, "", float(samples["mem.pct"])))
        load5, cores = samples.get("cpu.load5"), samples.get("cpu.cores")
        if isinstance(load5, int | float) and isinstance(cores, int | float) and cores > 0:
            out.append(Reading("load5_per_core", uuid, "", round(load5 / cores, 3)))
    elif event.topic == "fs.updated":
        for mount in data.get("mounts") or []:
            pct = mount.get("used_pct")
            if mount.get("stale") or not isinstance(pct, int | float):
                continue
            out.append(Reading("fs.used_pct", uuid, str(mount.get("mountpoint")), float(pct)))
    elif event.topic == "disk.updated":
        for disk in data.get("disks") or []:
            temp = disk.get("temp_c")
            if isinstance(temp, int | float) and disk.get("serial"):
                out.append(Reading("disk.temp_c", uuid, str(disk["serial"]), float(temp)))
    return out


@dataclass(frozen=True)
class Rule:
    id: int
    name: str
    metric: str
    node: str
    subject: str
    op: str
    value: float
    for_s: int
    severity: str

    def applies(self, reading: Reading) -> bool:
        return (
            reading.metric == self.metric
            and self.node in ("*", reading.uuid)
            and self.subject in ("*", "", reading.subject)
        )

    def past(self, value: float) -> bool:
        return value > self.value if self.op == ">" else value < self.value

    def back(self, value: float) -> bool:
        margin = abs(self.value) * HYSTERESIS
        return value < self.value - margin if self.op == ">" else value > self.value + margin


def fmt(metric: str, value: float) -> str:
    text = f"{value:.2f}" if metric == "load5_per_core" else f"{value:.1f}".removesuffix(".0")
    return text + UNITS.get(metric, "")


def load_rules() -> list[Rule]:
    with session_scope() as session:
        rows = session.scalars(select(Threshold).where(Threshold.enabled.is_(True))).all()
        return [
            Rule(r.id, r.name, r.metric, r.node, r.subject, r.op, r.value, r.for_s, r.severity)
            for r in rows
        ]


@dataclass
class _State:
    since: int | None = None  # first ts past the line (not yet breached)
    breached: bool = False


class ThresholdWatcher:
    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._rules: list[Rule] = []
        self._states: dict[tuple[int, str, str], _State] = {}

    def set_rules(self, rules: list[Rule]) -> None:
        """A rule deleted, disabled or edited starts over (no "recovered" for it)."""
        before = {rule.id: rule for rule in self._rules}
        same = {rule.id for rule in rules if before.get(rule.id) == rule}
        self._rules = rules
        self._states = {key: st for key, st in self._states.items() if key[0] in same}

    def handle(self, event: Event) -> None:
        for reading in readings_of(event):
            for rule in self._rules:
                if rule.applies(reading):
                    self._step(rule, reading, event.ts)

    def _step(self, rule: Rule, reading: Reading, ts: int) -> None:
        key = (rule.id, reading.uuid, reading.subject)
        state = self._states.setdefault(key, _State())
        if state.breached:
            if rule.back(reading.value):
                state.breached = False
                state.since = None
                self._publish("metric.threshold.recovered", rule, reading)
            return
        if not rule.past(reading.value):
            state.since = None
            return
        if state.since is None:
            state.since = ts
        if ts - state.since >= rule.for_s:
            state.breached = True
            self._publish("metric.threshold.breached", rule, reading, ts - state.since)

    def _publish(self, topic: str, rule: Rule, reading: Reading, held_s: int = 0) -> None:
        data = {
            "threshold_id": rule.id,
            "name": rule.name,
            "metric": rule.metric,
            "uuid": reading.uuid,
            "subject": reading.subject or None,
            "op": rule.op,
            "severity": rule.severity,
            "reading": fmt(rule.metric, reading.value),
            "limit": fmt(rule.metric, rule.value),
        }
        if topic.endswith("breached") and held_s:
            data["duration_s"] = held_s
        self._bus.publish(topic, data)


async def threshold_watch(bus: EventBus, queue: asyncio.Queue[Event] | None = None) -> None:
    watcher = ThresholdWatcher(bus)
    queue = queue or bus.subscribe()
    seen = -1
    try:
        while True:
            event = await queue.get()
            if event.topic not in ("metrics.live", "fs.updated", "disk.updated"):
                continue
            try:
                if seen != version:  # the rules changed: reload them (off the loop)
                    seen = version
                    watcher.set_rules(await asyncio.to_thread(load_rules))
                watcher.handle(event)  # publishes: must run on the loop
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("threshold check failed for %s", event.topic)
    finally:
        bus.unsubscribe(queue)
