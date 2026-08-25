"""Backups widget: the CronJobs that take your backups, each with its last
run (result, duration, size), its next scheduled run and an `overdue` flag
when no success landed within the expected interval. A hub-side watch turns
overdue transitions into `backup.overdue` / `backup.recovered` events so an
alert rule can forward them.

The size comes from the Job's log: the reference backup script prints
`bifrost.size=<bytes>` as its last line; any CronJob that does the same gets
a size, the rest just show duration."""

import asyncio
import contextlib
import json
import logging
import re
import time
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.bus import EventBus
from app.db import session_scope
from app.k8s import ops
from app.k8s.cron import next_run
from app.models import K8sCronJob, K8sJobRun, Widget
from app.widgets.base import WidgetType, register

logger = logging.getLogger("bifrost.widgets.backups")

SIZE_LINE = re.compile(r"bifrost\.size=(\d+)")
WATCH_INTERVAL_S = 600
STARTUP_DELAY_S = 120
LOG_TAIL = 50


class BackupsConfig(BaseModel):
    # k8s:<cluster>:cronjob:<namespace>:<name>
    cronjobs: list[str] = Field(default_factory=list, max_length=20)
    expect_every_h: int = Field(default=24 * 7, ge=1, le=24 * 400)


# job name → size in bytes (None when the log carried no size line). A
# finished Job's log never changes, so an entry is final.
_sizes: dict[str, int | None] = {}
# (widget id, target) → overdue, from the last watch tick.
_overdue: dict[tuple[int, str], bool] = {}


def _parse(target: str) -> tuple[int, str, str] | None:
    parts = target.split(":", 4)
    if len(parts) != 5 or parts[0] != "k8s" or parts[2] != "cronjob" or not parts[1].isdigit():
        return None
    return int(parts[1]), parts[3], parts[4]


async def _live_spec(cluster_id: int, ns: str, name: str) -> dict | None:
    """schedule / timeZone / suspend as the cluster holds them now; None when
    the API does not answer (the DB row stands in)."""
    try:
        client = ops.client_for(cluster_id)
    except LookupError:
        return None
    try:
        obj = await client.get(ops.WORKLOAD_PATHS["cronjob"].format(ns=ns, name=name))
        return obj.get("spec") or {}
    except (httpx.HTTPError, LookupError, ValueError):
        return None
    finally:
        await client.close()


async def _job_size(cluster_id: int, ns: str, job_name: str) -> int | None:
    if job_name in _sizes:
        return _sizes[job_name]
    client = ops.client_for(cluster_id)
    try:
        pods = await client.list_items(
            f"/api/v1/namespaces/{ns}/pods", params={"labelSelector": f"job-name={job_name}"}
        )
    finally:
        await client.close()
    if not pods:
        return None
    pod = pods[0]["metadata"]["name"]
    size: int | None = None
    async for line in ops.log_lines(cluster_id, ns, pod, tail=LOG_TAIL):
        match = SIZE_LINE.search(line)
        if match:
            size = int(match.group(1))
    _sizes[job_name] = size
    return size


def _last_run(cronjob_id: int) -> tuple[K8sJobRun | None, int | None]:
    """(latest run, ts of the latest successful run)."""
    with session_scope() as session:
        runs = session.scalars(
            select(K8sJobRun)
            .where(K8sJobRun.cronjob_id == cronjob_id)
            .order_by(K8sJobRun.finished_ts.desc(), K8sJobRun.id.desc())
        ).all()
        latest = runs[0] if runs else None
        if latest is not None:
            session.expunge(latest)
        success = next((r.finished_ts for r in runs if r.succeeded), None)
    return latest, success


async def entry_for(target: str, expect_every_h: int, now: int | None = None) -> dict:
    now = now or int(time.time())
    parsed = _parse(target)
    if parsed is None:
        return {"target": target, "error": "not a cronjob target"}
    cluster_id, ns, name = parsed
    with session_scope() as session:
        row = session.scalar(
            select(K8sCronJob).where(
                K8sCronJob.cluster_id == cluster_id,
                K8sCronJob.namespace == ns,
                K8sCronJob.name == name,
            )
        )
        if row is None:
            return {"target": target, "name": name, "namespace": ns, "error": "unknown cronjob"}
        cronjob_id, schedule, suspended = row.id, row.schedule, row.suspended
    spec = await _live_spec(cluster_id, ns, name)
    timezone = None
    if spec is not None:
        schedule = spec.get("schedule") or schedule
        suspended = bool(spec.get("suspend", suspended))
        timezone = spec.get("timeZone")
    latest, last_success = _last_run(cronjob_id)
    last = None
    if latest is not None:
        size = None
        with contextlib.suppress(Exception):
            size = await _job_size(cluster_id, ns, latest.job_name)
        last = {
            "ts": latest.finished_ts or latest.started_ts,
            "duration_s": latest.duration_s,
            "succeeded": latest.succeeded,
            "size_bytes": size,
            "job_name": latest.job_name,
            "failure_reason": latest.failure_reason,
        }
    next_ts = None
    if schedule:
        with contextlib.suppress(ValueError):
            fire = next_run(schedule, datetime.fromtimestamp(now, UTC), timezone)
            next_ts = int(fire.timestamp()) if fire else None
    overdue = not suspended and (last_success is None or now - last_success > expect_every_h * 3600)
    return {
        "target": target,
        "name": name,
        "namespace": ns,
        "cluster_id": cluster_id,
        "schedule": schedule,
        "timezone": timezone,
        "suspended": suspended,
        "last": last,
        "last_success_ts": last_success,
        "next_ts": next_ts,
        "overdue": overdue,
        "expect_every_h": expect_every_h,
    }


async def fetch_backups(config: BackupsConfig) -> dict:
    entries = [await entry_for(target, config.expect_every_h) for target in config.cronjobs]
    return {
        "configured": bool(config.cronjobs),
        "expect_every_h": config.expect_every_h,
        "cronjobs": entries,
        "overdue": sum(1 for e in entries if e.get("overdue")),
    }


register(
    WidgetType(
        type_id="backups",
        config_model=BackupsConfig,
        fetch=fetch_backups,
        cache_ttl_s=60,
    )
)


# ── overdue watch ────────────────────────────────────────────────────────────


def _backups_widgets() -> list[tuple[int, BackupsConfig]]:
    with session_scope() as session:
        rows = session.scalars(
            select(Widget).where(Widget.type == "backups", Widget.enabled.is_(True))
        ).all()
        out = []
        for row in rows:
            with contextlib.suppress(ValueError):
                out.append((row.id, BackupsConfig.model_validate(json.loads(row.config_json))))
        return out


async def evaluate(bus: EventBus | None = None, now: int | None = None) -> None:
    """One watch tick: recompute every backups widget and announce overdue
    transitions. The first look at a widget only seeds its state — a widget
    added for a job that never ran must not fire on creation."""
    seen: set[tuple[int, str]] = set()
    for widget_id, config in _backups_widgets():
        for target in config.cronjobs:
            key = (widget_id, target)
            seen.add(key)
            try:
                entry = await entry_for(target, config.expect_every_h, now)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one cluster down must not stop the tick
                logger.debug("backup check failed for %s: %s", target, exc)
                continue
            if "error" in entry:
                continue
            previous = _overdue.get(key)
            current = bool(entry["overdue"])
            _overdue[key] = current
            if previous is None or previous == current or bus is None:
                continue
            bus.publish(
                "backup.overdue" if current else "backup.recovered",
                {
                    "subject": target,
                    "target": target,
                    "name": entry["name"],
                    "namespace": entry["namespace"],
                    "last_success_ts": entry["last_success_ts"],
                    "expect_every_h": config.expect_every_h,
                    "widget_id": widget_id,
                },
            )
    for key in set(_overdue) - seen:
        _overdue.pop(key, None)


async def backups_watch(bus: EventBus) -> None:
    await asyncio.sleep(STARTUP_DELAY_S)
    while True:
        with contextlib.suppress(Exception):
            await evaluate(bus)
        await asyncio.sleep(WATCH_INTERVAL_S)
