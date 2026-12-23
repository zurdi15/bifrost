"""Backups: the CronJobs that take them (mapper.is_backup), each with its last
run, its last good one, the next one due and whether it is late.

Late is read off the schedule, so there is nothing to configure: a fire time
went by, a grace period after it too, and no run has succeeded since. A watch
turns that into `backup.overdue` / `backup.recovered` events. A backup that
never ran at all counts from the day its CronJob was created.

The size comes from the Job's log: a backup script that prints
`bifrost.size=<bytes>` gets one, the rest just show duration."""

import asyncio
import logging
import re
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.bus import EventBus
from app.db import session_scope
from app.k8s import ops
from app.k8s.cron import next_run, prev_run
from app.models import K8sCronJob, K8sJobRun, NotifyState
from app.notify import catalog

logger = logging.getLogger("bifrost.k8s.backups")

SIZE_LINE = re.compile(r"bifrost\.size=(\d+)")
WATCH_INTERVAL_S = 600
STARTUP_DELAY_S = 120
LOG_TAIL = 50
GRACE_MIN_S = 3600
GRACE_MAX_S = 12 * 3600

# Runs whose log had no size to give: a finished log never changes.
_sizeless: set[int] = set()


def due_ts(schedule: str, timezone: str | None, now: int) -> int | None:
    """The latest fire time whose run should have succeeded by now. The grace
    is a quarter of the interval between runs, from one hour to twelve."""
    at = datetime.fromtimestamp(now, UTC)
    fired = prev_run(schedule, at, timezone)
    if fired is None:
        return None
    following = next_run(schedule, fired, timezone)
    interval = (following - fired).total_seconds() if following else GRACE_MAX_S * 4
    grace = min(max(interval / 4, GRACE_MIN_S), GRACE_MAX_S)
    if (at - fired).total_seconds() < grace:
        # That one still has time: judge by the one before.
        fired = prev_run(schedule, fired - timedelta(minutes=1), timezone)
    return int(fired.timestamp()) if fired else None


def _run_dict(run: K8sJobRun | None) -> dict | None:
    if run is None:
        return None
    return {
        "ts": run.finished_ts or run.started_ts,
        "duration_s": run.duration_s,
        "succeeded": run.succeeded,
        "size_bytes": run.size_bytes,
        "job_name": run.job_name,
        "failure_reason": run.failure_reason,
    }


def _entry(cronjob: K8sCronJob, runs: list[K8sJobRun], now: int) -> dict:
    good = next((r for r in runs if r.succeeded), None)
    last_success = max(
        (ts for ts in (good and good.finished_ts, cronjob.last_success_ts) if ts), default=None
    )
    next_ts = due = None
    if cronjob.schedule:
        try:
            fire = next_run(cronjob.schedule, datetime.fromtimestamp(now, UTC), cronjob.timezone)
            next_ts = int(fire.timestamp()) if fire else None
            due = due_ts(cronjob.schedule, cronjob.timezone, now)
        except ValueError:
            logger.debug("unreadable schedule %r of %s", cronjob.schedule, cronjob.name)
    since = last_success or cronjob.created_ts
    overdue = not cronjob.suspended and due is not None and since is not None and since < due
    return {
        "target": f"k8s:{cronjob.cluster_id}:cronjob:{cronjob.namespace}:{cronjob.name}",
        "cluster_id": cronjob.cluster_id,
        "namespace": cronjob.namespace,
        "name": cronjob.name,
        "schedule": cronjob.schedule,
        "timezone": cronjob.timezone,
        "suspended": cronjob.suspended,
        "running": cronjob.running,
        "last": _run_dict(runs[0] if runs else None),
        "last_success": _run_dict(good),
        "last_success_ts": last_success,
        "next_ts": None if cronjob.suspended else next_ts,
        "overdue": overdue,
        # The fire time it missed: nothing has succeeded since.
        "due_ts": due if overdue else None,
    }


def _entries(now: int) -> list[tuple[dict, int | None]]:
    """(entry, id of the last good run when its size is still unread)."""
    out = []
    with session_scope() as session:
        for cronjob in session.scalars(
            select(K8sCronJob)
            .where(K8sCronJob.backup.is_(True))
            .order_by(K8sCronJob.namespace, K8sCronJob.name)
        ):
            runs = list(
                session.scalars(
                    select(K8sJobRun)
                    .where(K8sJobRun.cronjob_id == cronjob.id)
                    .order_by(K8sJobRun.finished_ts.desc(), K8sJobRun.id.desc())
                )
            )
            good = next((r for r in runs if r.succeeded), None)
            unread = (
                good.id
                if good is not None and good.size_bytes is None and good.id not in _sizeless
                else None
            )
            out.append((_entry(cronjob, runs, now), unread))
    return out


async def _read_size(cluster_id: int, ns: str, job_name: str) -> int | None:
    client = ops.client_for(cluster_id)
    try:
        pods = await client.list_items(
            f"/api/v1/namespaces/{ns}/pods", params={"labelSelector": f"job-name={job_name}"}
        )
    finally:
        await client.close()
    size: int | None = None
    for pod in pods[:1]:
        async for line in ops.log_lines(cluster_id, ns, pod["metadata"]["name"], tail=LOG_TAIL):
            if match := SIZE_LINE.search(line):
                size = int(match.group(1))
    return size


async def list_backups(now: int | None = None) -> list[dict]:
    entries = _entries(now or int(time.time()))
    for entry, run_id in entries:
        if run_id is None:
            continue
        run = entry["last_success"]
        try:
            size = await _read_size(entry["cluster_id"], entry["namespace"], run["job_name"])
        except Exception as exc:  # noqa: BLE001 — a size is a nicety, the cluster may be away
            logger.debug("no size for %s: %s", run["job_name"], exc)
            continue
        if size is None:
            _sizeless.add(run_id)
            continue
        run["size_bytes"] = size
        if entry["last"] and entry["last"]["job_name"] == run["job_name"]:
            entry["last"]["size_bytes"] = size
        with session_scope() as session:
            row = session.get(K8sJobRun, run_id)
            if row is not None:
                row.size_bytes = size
    return [entry for entry, _ in entries]


# ── overdue watch ────────────────────────────────────────────────────────────


async def evaluate(bus: EventBus, now: int | None = None) -> None:
    """Announce what changed since the last time something was said about each
    backup (notify_states), so neither a hub restart nor an upgrade loses one."""
    now = now or int(time.time())
    # The watch also keeps sizes: the Job's pod may be gone when someone looks.
    entries = await list_backups(now)
    changed = []
    with session_scope() as session:
        for entry in entries:
            if entry["suspended"]:
                continue  # neither late nor on schedule: on hold
            state = session.get(NotifyState, catalog.backup_tag(entry))
            if entry["overdue"] != (state is not None and state.status == "warn"):
                changed.append(entry)
    for entry in changed:
        last = entry["last_success_ts"]
        bus.publish(
            "backup.overdue" if entry["overdue"] else "backup.recovered",
            {
                "subject": entry["target"],
                "target": entry["target"],
                "cluster_id": entry["cluster_id"],
                "namespace": entry["namespace"],
                "name": entry["name"],
                "last_success_ts": last,
                "due_ts": entry["due_ts"],
                "success_age_s": now - last if last else None,
                "late_s": now - entry["due_ts"] if entry["due_ts"] else None,
            },
        )


async def backups_watch(bus: EventBus) -> None:
    await asyncio.sleep(STARTUP_DELAY_S)
    while True:
        try:
            await evaluate(bus)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("backup check failed")
        await asyncio.sleep(WATCH_INTERVAL_S)
