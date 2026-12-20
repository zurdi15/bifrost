"""Inbox API: pagination, filters, read/archived, retention, live events."""

import time

from app.db import session_scope
from app.models import Notification, NotificationDelivery
from app.notify import inbox


def seed(n: int = 5, **overrides) -> list[int]:
    ids = []
    with session_scope() as session:
        for i in range(n):
            row = Notification(
                ts=int(time.time()) - (n - i),
                source="test",
                topic="node.status",
                status=overrides.get("status", "fail" if i % 2 else "ok"),
                category=overrides.get("category", "system"),
                title=f"n{i}",
                tag=overrides.get("tag", f"node:{i}"),
            )
            session.add(row)
            session.flush()
            ids.append(row.id)
    return ids


def test_pagination_newest_first(client):
    ids = seed(5)
    page = client.get("/api/v1/notifications?limit=2").json()
    assert [i["id"] for i in page["items"]] == [ids[4], ids[3]]
    assert page["next_before_id"] == ids[3]
    page2 = client.get(f"/api/v1/notifications?limit=2&before_id={ids[3]}").json()
    assert [i["id"] for i in page2["items"]] == [ids[2], ids[1]]
    last = client.get(f"/api/v1/notifications?limit=2&before_id={ids[1]}").json()
    assert [i["id"] for i in last["items"]] == [ids[0]] and last["next_before_id"] is None


def test_filters(client):
    seed(4)
    seed(2, status="ok", category="deploy", tag="deploy:x:1")
    alerts = client.get("/api/v1/notifications?channel=alerts").json()["items"]
    assert alerts and all(i["status"] == "fail" for i in alerts)
    deploys = client.get("/api/v1/notifications?channel=deploys").json()["items"]
    assert len(deploys) == 2 and all(i["channel"] == "deploys" for i in deploys)
    assert len(client.get("/api/v1/notifications?tag=deploy:x:1").json()["items"]) == 2
    assert len(client.get("/api/v1/notifications?status=ok,fail").json()["items"]) == 6
    assert client.get("/api/v1/notifications?limit=500").status_code == 422


def test_read_unread_and_event(client):
    ids = seed(3)
    assert client.get("/api/v1/notifications/unread").json() == {"count": 3}
    queue = client.portal.call(lambda: client.app.state.bus.subscribe())
    assert client.post("/api/v1/notifications/read", json={"ids": [ids[0]]}).json() == {
        "updated": 1
    }
    event = queue.get_nowait()
    assert event.topic == "notify.read" and event.data == {"ids": [ids[0]]}
    assert client.get("/api/v1/notifications?unread=true").json()["items"][-1]["id"] == ids[1]
    assert client.post("/api/v1/notifications/read", json={"all_before_id": ids[2]}).json() == {
        "updated": 2
    }
    assert client.get("/api/v1/notifications/unread").json() == {"count": 0}
    assert client.post("/api/v1/notifications/read", json={}).status_code == 422


def test_archive_and_detail(client):
    (nid,) = seed(1)
    with session_scope() as session:
        session.add(
            NotificationDelivery(
                notification_id=nid,
                channel="telegram",
                target="1",
                status="sent",
                next_attempt_at=0,
            )
        )
    detail = client.get(f"/api/v1/notifications/{nid}").json()
    assert detail["deliveries"][0]["channel"] == "telegram"
    assert detail["actions"] == [] and detail["data"] == {}
    assert client.post(f"/api/v1/notifications/{nid}/archive").status_code == 204
    assert client.get("/api/v1/notifications").json()["items"] == []
    assert len(client.get("/api/v1/notifications?archived=true").json()["items"]) == 1
    assert client.post(f"/api/v1/notifications/{nid}/unarchive").status_code == 204
    assert len(client.get("/api/v1/notifications").json()["items"]) == 1
    assert client.get("/api/v1/notifications/999999").status_code == 404


def test_retention_cascades(client, monkeypatch):
    (old,) = seed(1)
    (new,) = seed(1)
    with session_scope() as session:
        session.get(Notification, old).ts = int(time.time()) - 100 * 86400
        session.add(
            NotificationDelivery(
                notification_id=old, channel="webhook", target="x", status="sent", next_attempt_at=0
            )
        )
    assert inbox.purge() == 1
    with session_scope() as session:
        assert session.get(Notification, old) is None
        assert session.get(Notification, new) is not None
        assert session.query(NotificationDelivery).count() == 0
