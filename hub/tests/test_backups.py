import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.k8s import backups, mapper, ops
from tests.test_containers import wait_for

DAY = 86400
HOUR = 3600
MADRID = ZoneInfo("Europe/Madrid")
SCHEDULE = "0 3 5,15,25 * *"


def at(*args: int) -> int:
    return int(datetime(*args, tzinfo=MADRID).timestamp())


class FakeCluster:
    def __init__(self) -> None:
        self.log_reads = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/namespaces/admin/pods":
            job = request.url.params["labelSelector"].removeprefix("job-name=")
            return httpx.Response(200, json={"items": [{"metadata": {"name": f"{job}-x"}}]})
        if path.endswith("/log"):
            self.log_reads += 1
            return httpx.Response(200, content=b"rsync done\nbifrost.size=123456789 x=1\n")
        return httpx.Response(404, json={"message": f"no route {path}"})


@pytest.fixture
def cluster(client, monkeypatch):
    api = FakeCluster()
    monkeypatch.setattr(ops, "transport", httpx.MockTransport(api.handler))
    backups._sizeless.clear()
    return api


def seed(*, runs: list[tuple[int, bool]], name: str = "volume-backup", **fields) -> str:
    """runs: (finished_ts, succeeded)."""
    from app.db import session_scope
    from app.models import K8sCluster, K8sCronJob, K8sJobRun

    with session_scope() as session:
        cluster = session.query(K8sCluster).first()
        if cluster is None:
            cluster = K8sCluster(name="k3s@test", api_url="https://x:6443")
            session.add(cluster)
            session.flush()
        values = {
            "schedule": SCHEDULE,
            "timezone": "Europe/Madrid",
            "backup": True,
            "created_ts": at(2026, 1, 1),
            **fields,
        }
        cronjob = K8sCronJob(cluster_id=cluster.id, namespace="admin", name=name, **values)
        session.add(cronjob)
        session.flush()
        for ts, ok in runs:
            session.add(
                K8sJobRun(
                    cronjob_id=cronjob.id,
                    job_name=f"{name}-{ts}",
                    started_ts=ts - 900,
                    finished_ts=ts,
                    succeeded=ok,
                    duration_s=900,
                    failure_reason=None if ok else "rsync exited 23",
                )
            )
        return f"k8s:{cluster.id}:cronjob:admin:{name}"


def test_which_cronjobs_are_backups():
    assert mapper.is_backup({"name": "volume-backup"})
    assert not mapper.is_backup({"name": "db-dump"})
    assert mapper.is_backup({"name": "db-dump", "annotations": {"bifrost.backup": "true"}})
    assert mapper.is_backup({"name": "db-dump", "labels": {"bifrost.backup": "yes"}})
    assert not mapper.is_backup({"name": "backup-report", "annotations": {"bifrost.backup": "no"}})


def test_due_leaves_a_grace_after_each_fire():
    due = lambda now: backups.due_ts(SCHEDULE, "Europe/Madrid", now)  # noqa: E731
    fifteenth, twentyfifth = at(2026, 12, 15, 3), at(2026, 12, 25, 3)
    assert due(at(2026, 12, 24, 12)) == fifteenth
    # Every ten days: the grace stops at twelve hours.
    assert due(at(2026, 12, 25, 14)) == fifteenth
    assert due(at(2026, 12, 25, 16)) == twentyfifth
    # Hourly: a grace of one hour, so the last-but-one fire is the judge.
    noon = at(2026, 12, 24, 12)
    assert backups.due_ts("0 * * * *", None, noon + 60) == noon - HOUR
    # Daily: six hours.
    three = at(2026, 12, 24, 3)
    assert backups.due_ts("0 3 * * *", "Europe/Madrid", three + 5 * HOUR) == three - DAY
    assert backups.due_ts("0 3 * * *", "Europe/Madrid", three + 7 * HOUR) == three


def test_backups_endpoint(client, cluster):
    now = int(time.time())
    target = seed(
        runs=[(now - 900, False), (now - DAY, True), (now - 11 * DAY, True)],
        last_success_ts=now - DAY,
    )
    seed(runs=[], name="db-dump", backup=False)

    rows = client.get("/api/v1/k8s/backups").json()
    assert [r["target"] for r in rows] == [target]
    row = rows[0]
    assert row["last"]["succeeded"] is False
    assert row["last"]["failure_reason"] == "rsync exited 23"
    assert row["last_success"]["ts"] == now - DAY
    assert row["last_success"]["size_bytes"] == 123456789
    assert row["last_success_ts"] == now - DAY
    fire = datetime.fromtimestamp(row["next_ts"], MADRID)
    assert fire.day in (5, 15, 25) and fire.hour == 3 and row["next_ts"] > now

    # The size is kept: the log is read once, whatever restarts.
    client.get("/api/v1/k8s/backups")
    assert cluster.log_reads == 1


def test_overdue_rules(client, cluster):
    now = at(2026, 12, 25, 16)

    def overdue(**kwargs) -> bool:
        name = f"backup-{len(kwargs)}-{time.monotonic_ns()}"
        seed(name=name, **kwargs)
        rows = client.portal.call(backups.list_backups, now)
        return next(r for r in rows if r["name"] == name)["overdue"]

    assert overdue(runs=[(at(2026, 12, 15, 5), True)])
    assert not overdue(runs=[(at(2026, 12, 25, 5), True)])
    # A failed one does not count, a good one by hand later on does.
    assert overdue(runs=[(at(2026, 12, 25, 5), False)])
    assert not overdue(runs=[(at(2026, 12, 25, 5), False), (at(2026, 12, 25, 9), True)])
    # The cluster remembers a success whose Job is gone.
    assert not overdue(runs=[], last_success_ts=at(2026, 12, 25, 5))
    # Never ran: from its creation on.
    assert overdue(runs=[])
    assert not overdue(runs=[], created_ts=at(2026, 12, 25, 10))
    assert not overdue(runs=[], created_ts=None)
    assert not overdue(runs=[], suspended=True)
    assert not overdue(runs=[], schedule="not a schedule")


def test_overdue_is_told_once_even_across_restarts(client, cluster):
    from app.db import session_scope
    from app.models import K8sCronJob, NotifyState

    seed(runs=[(at(2026, 12, 15, 5), True)])
    bus = client.app.state.bus
    now = at(2026, 12, 25, 16)

    def events(kind: str) -> list[dict]:
        return client.get("/api/v1/events", params={"kind": kind}).json()

    def told() -> str | None:
        with session_scope() as session:
            state = session.query(NotifyState).filter(NotifyState.tag.like("backup:%")).first()
            return state.status if state else None

    # On schedule: nothing to say, not even the first time.
    client.portal.call(backups.evaluate, bus, at(2026, 12, 20, 12))
    assert told() is None

    client.portal.call(backups.evaluate, bus, now)
    wait_for(lambda: told() == "warn" or None)
    payload = wait_for(lambda: events("backup.overdue") or None)[0]["payload"]
    assert payload["name"] == "volume-backup"
    assert payload["late_s"] == 13 * HOUR

    from app.notify.render import render

    rendered = render("backup.overdue", payload, "es")
    assert rendered.title == "Backup volume-backup atrasado"
    assert rendered.body == (
        "Tocaba hace 13 h y no ha salido bien.\nEl último correcto es de hace 10 d."
    )
    assert rendered.actions[0]["kind"] == "k8s.cronjob.run"
    assert rendered.actions[0]["target"] == payload["target"]

    # Nothing here lives in memory: a second look is what a restart does.
    client.portal.call(backups.evaluate, bus, now + 600)
    assert len(events("backup.overdue")) == 1

    # On hold: neither late nor recovered.
    with session_scope() as session:
        session.query(K8sCronJob).one().suspended = True
    client.portal.call(backups.evaluate, bus, now + 700)
    with session_scope() as session:
        row = session.query(K8sCronJob).one()
        row.suspended, row.last_success_ts = False, now + 800
    assert events("backup.recovered") == []

    client.portal.call(backups.evaluate, bus, now + 900)
    wait_for(lambda: events("backup.recovered") or None)
    wait_for(lambda: told() == "ok" or None)
    client.portal.call(backups.evaluate, bus, now + 1000)
    assert len(events("backup.recovered")) == 1
