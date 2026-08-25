import time

import httpx

from app.k8s import ops
from app.widgets import backups
from tests.test_containers import wait_for

TARGET_TEMPLATE = "k8s:{cluster}:cronjob:admin:volume-backup"
DAY = 86400


class FakeCluster:
    def __init__(self) -> None:
        self.log_reads = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/apis/batch/v1/namespaces/admin/cronjobs/volume-backup":
            return httpx.Response(
                200,
                json={
                    "metadata": {"name": "volume-backup"},
                    "spec": {
                        "schedule": "0 3 5,15,25 * *",
                        "timeZone": "Europe/Madrid",
                        "suspend": False,
                    },
                },
            )
        if path == "/api/v1/namespaces/admin/pods":
            assert request.url.params["labelSelector"] == "job-name=volume-backup-29200000"
            return httpx.Response(
                200, json={"items": [{"metadata": {"name": "volume-backup-29200000-x"}}]}
            )
        if path == "/api/v1/namespaces/admin/pods/volume-backup-29200000-x/log":
            self.log_reads += 1
            return httpx.Response(
                200, content=b"rsync done\nrotated weekly.1\nbifrost.size=123456789\n"
            )
        return httpx.Response(404, json={"message": f"no route {path}"})


def seed(client, monkeypatch, *, success_age_s: int) -> str:
    from app.db import session_scope
    from app.models import K8sCluster, K8sCronJob, K8sJobRun

    api = FakeCluster()
    monkeypatch.setattr(ops, "transport", httpx.MockTransport(api.handler))
    backups._sizes.clear()
    backups._overdue.clear()
    now = int(time.time())
    with session_scope() as session:
        cluster = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(cluster)
        session.flush()
        cronjob = K8sCronJob(
            cluster_id=cluster.id,
            namespace="admin",
            name="volume-backup",
            schedule="0 3 5,15,25 * *",
            suspended=False,
        )
        session.add(cronjob)
        session.flush()
        session.add(
            K8sJobRun(
                cronjob_id=cronjob.id,
                job_name="volume-backup-29100000",
                started_ts=now - success_age_s - 12 * DAY,
                finished_ts=now - success_age_s - 12 * DAY + 800,
                succeeded=False,
                duration_s=800,
                failure_reason="rsync exited 23",
            )
        )
        session.add(
            K8sJobRun(
                cronjob_id=cronjob.id,
                job_name="volume-backup-29200000",
                started_ts=now - success_age_s - 900,
                finished_ts=now - success_age_s,
                succeeded=True,
                duration_s=900,
            )
        )
        target = TARGET_TEMPLATE.format(cluster=cluster.id)
    client.app.state.fake_cluster = api
    return target


def test_backups_widget_reports_last_run_size_and_next_fire(client, monkeypatch):
    target = seed(client, monkeypatch, success_age_s=2 * DAY)
    widget = client.post(
        "/api/v1/widgets",
        json={"type": "backups", "config": {"cronjobs": [target], "expect_every_h": 24 * 12}},
    ).json()

    data = client.get(f"/api/v1/widgets/{widget['id']}/data").json()["data"]
    assert data["configured"] is True
    assert data["overdue"] == 0
    entry = data["cronjobs"][0]
    assert entry["name"] == "volume-backup"
    assert entry["schedule"] == "0 3 5,15,25 * *"
    assert entry["timezone"] == "Europe/Madrid"
    assert entry["suspended"] is False
    assert entry["last"]["succeeded"] is True
    assert entry["last"]["duration_s"] == 900
    assert entry["last"]["size_bytes"] == 123456789
    assert entry["last"]["job_name"] == "volume-backup-29200000"
    assert entry["overdue"] is False
    # The next fire is a 5th/15th/25th at 03:00 Madrid, in the future.
    assert entry["next_ts"] > time.time()
    from datetime import datetime
    from zoneinfo import ZoneInfo

    fire = datetime.fromtimestamp(entry["next_ts"], ZoneInfo("Europe/Madrid"))
    assert fire.day in (5, 15, 25) and fire.hour == 3 and fire.minute == 0

    # A finished Job's log is read once, whatever the cache does.
    from app.widgets.base import REGISTRY

    REGISTRY["backups"]._cache.clear()
    client.get(f"/api/v1/widgets/{widget['id']}/data")
    assert client.app.state.fake_cluster.log_reads == 1

    # Bad and unknown targets are reported, never a crash.
    other = client.post(
        "/api/v1/widgets",
        json={"type": "backups", "config": {"cronjobs": ["docker:x:y", target + "-nope"]}},
    ).json()
    data = client.get(f"/api/v1/widgets/{other['id']}/data").json()["data"]
    assert data["cronjobs"][0]["error"] == "not a cronjob target"
    assert data["cronjobs"][1]["error"] == "unknown cronjob"


def test_overdue_transitions_publish_events(client, monkeypatch):
    target = seed(client, monkeypatch, success_age_s=3 * DAY)
    widget = client.post(
        "/api/v1/widgets",
        json={"type": "backups", "config": {"cronjobs": [target], "expect_every_h": 24 * 7}},
    ).json()
    bus = client.app.state.bus

    def events(kind: str) -> list[dict]:
        return client.get("/api/v1/events", params={"kind": kind}).json()

    # First look seeds the state silently.
    client.portal.call(backups.evaluate, bus)
    assert events("backup.overdue") == []

    # Tightening the expectation makes the 3-day-old success overdue.
    client.patch(
        f"/api/v1/widgets/{widget['id']}",
        json={"config": {"cronjobs": [target], "expect_every_h": 24}},
    )
    client.portal.call(backups.evaluate, bus)
    overdue = wait_for(lambda: events("backup.overdue") or None)
    assert overdue[0]["severity"] == "warning"
    assert overdue[0]["payload"]["name"] == "volume-backup"
    assert overdue[0]["payload"]["expect_every_h"] == 24
    assert overdue[0]["subject"] == target

    # Same state again: no repeat.
    client.portal.call(backups.evaluate, bus)
    assert len(events("backup.overdue")) == 1

    # Relaxing it again recovers.
    client.patch(
        f"/api/v1/widgets/{widget['id']}",
        json={"config": {"cronjobs": [target], "expect_every_h": 24 * 7}},
    )
    client.portal.call(backups.evaluate, bus)
    recovered = wait_for(lambda: events("backup.recovered") or None)
    assert recovered[0]["payload"]["target"] == target

    # Alert rendering knows both.
    from app.alerts.engine import render_message
    from app.bus import Event

    title, body = render_message(Event(topic="backup.overdue", data=overdue[0]["payload"]))
    assert "OVERDUE" in title and "24h" in body
    title, _ = render_message(Event(topic="backup.recovered", data={"name": "volume-backup"}))
    assert "back on schedule" in title

    # Config is validated like every widget type.
    assert (
        client.post(
            "/api/v1/widgets", json={"type": "backups", "config": {"expect_every_h": 0}}
        ).status_code
        == 422
    )
    listed = {w["id"]: w for w in client.get("/api/v1/widgets").json()}
    assert listed[widget["id"]]["type"] == "backups"
