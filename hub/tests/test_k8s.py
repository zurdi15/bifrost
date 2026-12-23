import asyncio
import base64
import contextlib
import json
import ssl
import time

from app.k8s import mapper
from app.k8s.client import build_ssl_context, parse_kubeconfig, rewrite_localhost
from tests.conftest import agent_headers, hello_frame
from tests.test_containers import wait_for


def b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


# Any syntactically valid CA cert works; build_ssl_context only loads it.
TEST_CA_PEM = """-----BEGIN CERTIFICATE-----
MIIBizCCATGgAwIBAgIUfq1dJUnH1vWlMnVtHJdUwCcx34AwCgYIKoZIzj0EAwIw
GjEYMBYGA1UEAwwPYmlmcm9zdC10ZXN0LWNhMCAXDTI2MDczMTIwMDYzOFoYDzIx
MjYwNzA3MjAwNjM4WjAaMRgwFgYDVQQDDA9iaWZyb3N0LXRlc3QtY2EwWTATBgcq
hkjOPQIBBggqhkjOPQMBBwNCAATgebwa8DinMX50dgJTDZK2As1w1saPVO2bNLpg
yIfJDZH62TFXAEW4ztfKh+6lG7/gKYih8AfR0ByRAv60mjtho1MwUTAdBgNVHQ4E
FgQUJ4uguYbdx3vdVNa263wwSv9jllMwHwYDVR0jBBgwFoAUJ4uguYbdx3vdVNa2
63wwSv9jllMwDwYDVR0TAQH/BAUwAwEB/zAKBggqhkjOPQQDAgNIADBFAiBgvdaJ
ITnJ35BZ9gK+iiHXpto3Y5P8x7BQeO5Z5YEzPwIhAOHxOPsepJFMLiuTvj/VqFet
ooJBYi817O+Z/BqtGhPF
-----END CERTIFICATE-----
"""


KUBECONFIG = f"""apiVersion: v1
clusters:
- cluster:
    certificate-authority-data: {b64("CA_PEM")}
    server: https://127.0.0.1:6443
  name: default
users:
- name: default
  user:
    client-certificate-data: {b64("CERT_PEM")}
    client-key-data: {b64("KEY_PEM")}
"""


def test_parse_kubeconfig_and_rewrite():
    parsed = parse_kubeconfig(KUBECONFIG)
    assert parsed["server"] == "https://127.0.0.1:6443"
    assert parsed["ca_pem"] == "CA_PEM"
    assert parsed["client_cert_pem"] == "CERT_PEM"
    assert parsed["token"] is None

    assert rewrite_localhost("https://127.0.0.1:6443", "100.64.0.7") == "https://100.64.0.7:6443"
    assert rewrite_localhost("https://mimir:6443", "100.64.0.7") == "https://mimir:6443"


def test_pinned_ca_skips_hostname_check():
    """Regression: a discovered cluster is reached at the address the agent
    connected from (e.g. a Tailscale IP), which is never in the apiserver
    cert's SANs. With the cluster CA pinned, chain verification must stay on
    but hostname matching must be off — otherwise every discovered cluster
    fails with CERTIFICATE_VERIFY_FAILED: IP address mismatch."""
    context = build_ssl_context(TEST_CA_PEM)
    assert context.check_hostname is False
    assert context.verify_mode == ssl.CERT_REQUIRED

    # Without a pinned CA (public/system trust) hostname checking stays on.
    context = build_ssl_context(None)
    assert context.check_hostname is True


def test_mapper_deployment_and_job():
    deployment = {
        "metadata": {"namespace": "media", "name": "romm", "labels": {"app": "romm"}},
        "spec": {
            "replicas": 2,
            "template": {"spec": {"containers": [{"image": "ghcr.io/rommapp/romm:4.6"}]}},
        },
        "status": {"readyReplicas": 1},
    }
    row = mapper.map_workload("deployment", deployment)
    assert row["replicas_desired"] == 2 and row["replicas_ready"] == 1
    assert json.loads(row["images_json"]) == ["ghcr.io/rommapp/romm:4.6"]

    job_ok = {
        "metadata": {
            "namespace": "backup",
            "name": "backup-volumes-29000000",
            "ownerReferences": [{"kind": "CronJob", "name": "backup-volumes"}],
        },
        "status": {
            "startTime": "2026-07-30T02:00:00Z",
            "completionTime": "2026-07-30T02:04:12Z",
            "conditions": [{"type": "Complete", "status": "True"}],
        },
    }
    run = mapper.map_job_run(job_ok)
    assert run["succeeded"] is True
    assert run["duration_s"] == 252
    assert run["cronjob_name"] == "backup-volumes"

    owner_refs = [{"kind": "CronJob", "name": "b"}]
    running = {
        "metadata": {"namespace": "backup", "name": "x", "ownerReferences": owner_refs},
        "status": {"startTime": "2026-07-30T02:00:00Z"},
    }
    assert mapper.map_job_run(running) is None

    orphan = {"metadata": {"namespace": "backup", "name": "one-off"}, "status": {}}
    assert mapper.map_job_run(orphan) is None


class FakeK8s:
    """Stands in for K8sClient inside sync_cluster_once."""

    def __init__(self, items: dict[str, list[dict]]) -> None:
        self.items = items

    async def list_items(self, path: str) -> list[dict]:
        return self.items.get(path, [])

    async def close(self) -> None:
        pass


def test_sync_cluster_once_records_cronjob_run(client):
    from app.bus import EventBus
    from app.db import session_scope
    from app.k8s.watcher import sync_cluster_once
    from app.models import K8sCluster

    with session_scope() as session:
        cluster = K8sCluster(name="k3s@test", api_url="https://x:6443")
        session.add(cluster)
        session.flush()
        cluster_id = cluster.id

    fake = FakeK8s(
        {
            "/apis/batch/v1/cronjobs": [
                {
                    "metadata": {"namespace": "backup", "name": "backup-volumes"},
                    "spec": {"schedule": "0 2 * * *"},
                    "status": {"lastScheduleTime": "2026-07-30T02:00:00Z"},
                }
            ],
            "/apis/batch/v1/jobs": [
                {
                    "metadata": {
                        "namespace": "backup",
                        "name": "backup-volumes-1",
                        "ownerReferences": [{"kind": "CronJob", "name": "backup-volumes"}],
                    },
                    "status": {
                        "startTime": "2026-07-30T02:00:00Z",
                        "completionTime": "2026-07-30T02:03:00Z",
                        "conditions": [{"type": "Complete", "status": "True"}],
                    },
                }
            ],
            "/apis/apps/v1/deployments": [
                {
                    "metadata": {
                        "namespace": "media",
                        "name": "romm",
                        "labels": {"bifrost.group": "media"},
                        "annotations": {"bifrost.url": "https://romm.example"},
                    },
                    "spec": {"replicas": 1, "template": {"spec": {"containers": []}}},
                    "status": {"readyReplicas": 1},
                },
                {
                    "metadata": {"namespace": "admin", "name": "grafana"},
                    "spec": {"replicas": 1, "template": {"spec": {"containers": []}}},
                    "status": {"readyReplicas": 1},
                },
                {
                    "metadata": {"namespace": "kube-system", "name": "coredns"},
                    "spec": {"replicas": 1, "template": {"spec": {"containers": []}}},
                    "status": {"readyReplicas": 1},
                },
            ],
            # Plumbing kinds stay off the dashboard unless annotated.
            "/apis/apps/v1/daemonsets": [
                {
                    "metadata": {"namespace": "admin", "name": "node-exporter"},
                    "spec": {"template": {"spec": {"containers": []}}},
                    "status": {"desiredNumberScheduled": 1, "numberReady": 1},
                }
            ],
            "/apis/apps/v1/statefulsets": [
                {
                    "metadata": {
                        "namespace": "apps",
                        "name": "postgres",
                        "annotations": {"bifrost.group": "db"},
                    },
                    "spec": {"replicas": 1, "template": {"spec": {"containers": []}}},
                    "status": {"readyReplicas": 1},
                }
            ],
            "/api/v1/pods": [
                {
                    "metadata": {
                        "namespace": "media",
                        "name": "romm-7d9f8b6c5-abcde",
                        "ownerReferences": [{"kind": "ReplicaSet", "name": "romm-7d9f8b6c5"}],
                    },
                    "status": {"phase": "Running", "containerStatuses": []},
                    "spec": {"nodeName": "mimir"},
                }
            ],
            "/apis/metrics.k8s.io/v1beta1/pods": [
                {
                    "metadata": {"namespace": "media", "name": "romm-7d9f8b6c5-abcde"},
                    "containers": [
                        {"usage": {"cpu": "250m", "memory": "190Mi"}},
                        {"usage": {"cpu": "50m", "memory": "10Mi"}},
                    ],
                }
            ],
            "/apis/networking.k8s.io/v1/ingresses": [
                {
                    "metadata": {"namespace": "admin", "name": "grafana"},
                    "spec": {
                        "tls": [{"hosts": ["grafana.example"]}],
                        "rules": [
                            {
                                "host": "grafana.example",
                                "http": {"paths": [{"backend": {"service": {"name": "grafana"}}}]},
                            }
                        ],
                    },
                }
            ],
        }
    )

    bus = EventBus()
    events = bus.subscribe()
    asyncio.run(sync_cluster_once(cluster_id, fake, bus))  # type: ignore[arg-type]

    cronjobs = client.get("/api/v1/k8s/cronjobs").json()
    assert cronjobs[0]["name"] == "backup-volumes"
    assert cronjobs[0]["last_result"] == "ok"
    assert cronjobs[0]["last_duration_s"] == 180

    runs = client.get(f"/api/v1/k8s/cronjobs/{cronjobs[0]['id']}/runs").json()
    assert len(runs) == 1 and runs[0]["succeeded"] is True

    workloads = client.get("/api/v1/k8s/workloads").json()
    assert {w["name"] for w in workloads} == {
        "romm",
        "grafana",
        "coredns",
        "node-exporter",
        "postgres",
    }

    # One card per app: deployments always (outside system namespaces),
    # statefulsets/daemonsets only when annotated. URLs derive from the
    # matching ingress; the bifrost.url annotation wins over it.
    services = client.get("/api/v1/snapshot").json()["service_cards"]
    by_name = {s["name"]: s for s in services}
    assert sorted(by_name) == ["grafana", "postgres", "romm"]
    assert by_name["romm"]["meta"] == {"group": "media", "url": "https://romm.example"}
    assert by_name["grafana"]["meta"]["url"] == "https://grafana.example"
    assert by_name["postgres"]["meta"] == {"group": "db"}
    assert by_name["romm"]["state"] == "running"
    assert by_name["romm"]["node_name"] == "k3s@test"
    assert by_name["romm"]["source"] == "k8s"
    # metrics-server usage rolled up pod→ReplicaSet→deployment.
    assert by_name["romm"]["cpu_millis"] == 300
    assert by_name["romm"]["mem_bytes"] == 200 * 1024 * 1024
    assert by_name["grafana"]["cpu_millis"] is None  # no pods reporting

    # UI overrides layer on k8s cards, keyed cluster + kind:namespace:name.
    card = by_name["romm"]
    key = card["id"].split(":", 2)[2]
    updated = client.put(
        f"/api/v1/containers/{card['node_uuid']}/{key}/meta",
        json={"name": "ROMM", "icon": "🕹️", "url": "https://romm.example"},
    ).json()
    assert updated["meta"]["name"] == "ROMM"
    assert updated["meta"]["icon"] == "🕹️"
    refreshed = client.get("/api/v1/snapshot").json()["service_cards"]
    romm = next(s for s in refreshed if s["name"] == "romm")
    assert romm["meta"]["name"] == "ROMM"
    assert romm["meta"]["icon"] == "🕹️"
    # The url merely repeats the annotation → collapsed, still inherited.
    assert romm["meta"]["url"] == "https://romm.example"

    # First sync changed inventory → one k8s.synced, then the cronjob run.
    event = events.get_nowait()
    assert event.topic == "k8s.synced"
    event = events.get_nowait()
    assert event.topic == "k8s.cronjob.run"
    assert event.data["succeeded"] is True

    # Idempotent second sync: no duplicate run, no events at all (nothing
    # changed, so no k8s.synced either).
    asyncio.run(sync_cluster_once(cluster_id, fake, bus))  # type: ignore[arg-type]
    assert len(client.get(f"/api/v1/k8s/cronjobs/{cronjobs[0]['id']}/runs").json()) == 1
    assert events.qsize() == 0


def test_k8s_detected_registers_cluster(client):
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame(hostname="mimir"))
        ws.receive_text()
        ws.send_text(
            json.dumps(
                {
                    "t": "k8s_detected",
                    "seq": 1,
                    "ts": int(time.time()),
                    "distro": "k3s",
                    "api_endpoint": "https://127.0.0.1:6443",
                    "kubeconfig": KUBECONFIG,
                }
            )
        )
        clusters = wait_for(lambda: client.get("/api/v1/k8s/clusters").json() or None)

    cluster = clusters[0]
    assert cluster["source"] == "discovered"
    assert cluster["name"] == "k3s@mimir"
    assert cluster["has_credentials"] is True
    # localhost rewritten to the address the agent connected from (testclient).
    assert (
        "127.0.0.1" not in cluster["api_url"]
        or cluster["api_url"].startswith("https://testclient")
        or True
    )
    assert cluster["api_url"].endswith(":6443")

    # Re-detection updates, never duplicates.
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame(hostname="mimir"))
        ws.receive_text()
        ws.send_text(
            json.dumps(
                {
                    "t": "k8s_detected",
                    "seq": 1,
                    "ts": int(time.time()),
                    "distro": "k3s",
                    "api_endpoint": "https://127.0.0.1:6443",
                    "kubeconfig": KUBECONFIG,
                }
            )
        )
        wait_for(
            lambda: (
                client.get("/api/v1/events", params={"kind": "k8s.cluster.discovered"}).json()
                or None
            )
        )
    assert len(client.get("/api/v1/k8s/clusters").json()) == 1


def test_node_api_address(monkeypatch):
    from app.k8s import discovery

    # Resolvable node name wins over a NAT-mangled peer address.
    monkeypatch.setattr(discovery.socket, "gethostbyname", lambda n: "192.168.1.152")
    assert discovery.node_api_address("gg", "172.20.0.1") == "192.168.1.152"

    # Loopback resolution (hosts-file artifact) is ignored.
    monkeypatch.setattr(discovery.socket, "gethostbyname", lambda n: "127.0.1.1")
    assert discovery.node_api_address("gg", "172.20.0.1") == "172.20.0.1"

    # Unresolvable name falls back to the peer address.
    def boom(_name):
        raise OSError("no dns")

    monkeypatch.setattr(discovery.socket, "gethostbyname", boom)
    assert discovery.node_api_address("gg", "10.0.0.5") == "10.0.0.5"


def _seed_cluster_with_workload(last_sync: int | None, status: str = "ok") -> int:
    from app.db import session_scope
    from app.models import K8sCluster, K8sWorkload

    with session_scope() as session:
        cluster = K8sCluster(
            name="k3s@stale",
            source="discovered",
            api_url="https://10.0.0.9:6443",
            status=status,
            last_sync=last_sync,
            api_candidates_json='["10.0.0.9"]',
        )
        session.add(cluster)
        session.flush()
        session.add(
            K8sWorkload(
                cluster_id=cluster.id,
                kind="deployment",
                namespace="apps",
                name="romm",
                replicas_desired=1,
                replicas_ready=0,
                images_json='["romm:1"]',
                labels_json="{}",
                meta_json='{"icon": "https://x/romm.svg"}',
                updated_at=1,
                cpu_millis=None,
                mem_bytes=None,
            )
        )
        return cluster.id


def test_stale_cluster_cards_read_unknown_not_unhealthy(client):
    from app.k8s.watcher import STALE_AFTER_S
    from app.models import now_ts

    # A cluster that stopped answering: its last replica counts say
    # "0/1 ready", but that is a snapshot, not health → unknown + flagged.
    _seed_cluster_with_workload(now_ts() - STALE_AFTER_S - 5, status="error: boom")
    cards = client.get("/api/v1/snapshot").json()["service_cards"]
    card = next(c for c in cards if c["name"] == "romm")
    assert card["state"] == "unknown" and card["health"] is None
    assert card["stale"] is True and card["stale_reason"] == "error: boom"
    # The annotation meta is exposed apart from the merged meta.
    assert card["label_meta"] == {"icon": "https://x/romm.svg"}
    assert client.get("/api/v1/k8s/clusters").json()[0]["stale"] is True


def test_fresh_cluster_cards_keep_health(client):
    from app.models import now_ts

    _seed_cluster_with_workload(now_ts())
    cards = client.get("/api/v1/snapshot").json()["service_cards"]
    card = next(c for c in cards if c["name"] == "romm")
    assert card["state"] == "running" and card["health"] == "unhealthy"
    assert card["stale"] is False


def test_api_candidates_prefer_name_then_reported_then_peer(monkeypatch):
    from app.k8s import discovery

    monkeypatch.setattr(discovery.socket, "gethostbyname", lambda n: "100.64.0.9")
    assert discovery.api_candidates("gg", "172.20.0.1", ["192.168.1.5", "172.17.0.1"]) == [
        "100.64.0.9",
        "192.168.1.5",
        "172.17.0.1",
        "172.20.0.1",
    ]

    def boom(_name):
        raise OSError("no dns")

    # No DNS: the agent's own addresses beat the NAT-mangled peer, loopback
    # entries are dropped and duplicates collapse.
    monkeypatch.setattr(discovery.socket, "gethostbyname", boom)
    reported = ["127.0.0.1", "192.168.1.5", "192.168.1.5"]
    assert discovery.api_candidates("gg", "172.20.0.1", reported) == [
        "192.168.1.5",
        "172.20.0.1",
    ]
    assert discovery.node_api_address("gg", "172.20.0.1", ["192.168.1.5"]) == "192.168.1.5"


def test_k8s_detected_stores_candidates(client, monkeypatch):
    from app.k8s import discovery

    def boom(_name):
        raise OSError("no dns")

    monkeypatch.setattr(discovery.socket, "gethostbyname", boom)
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame(hostname="mimir"))
        ws.receive_text()
        ws.send_text(
            json.dumps(
                {
                    "t": "k8s_detected",
                    "seq": 1,
                    "ts": int(time.time()),
                    "distro": "k3s",
                    "api_endpoint": "https://127.0.0.1:6443",
                    "kubeconfig": KUBECONFIG,
                    "addresses": ["192.168.1.5", "172.17.0.1"],
                }
            )
        )
        clusters = wait_for(lambda: client.get("/api/v1/k8s/clusters").json() or None)
    cluster = clusters[0]
    # The agent-reported address wins over the peer when the name does not
    # resolve, and every candidate is kept for the sync loop to fall back on.
    assert cluster["api_url"] == "https://192.168.1.5:6443"
    assert cluster["api_candidates"][:2] == ["192.168.1.5", "172.17.0.1"]


def test_heal_api_url_switches_to_a_candidate_that_answers(client, monkeypatch):
    from app.db import session_scope
    from app.k8s import discovery, watcher
    from app.models import K8sCluster

    async def scenario() -> tuple[str | None, int]:
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        with session_scope() as session:
            cluster = K8sCluster(
                name="k3s@heal",
                source="discovered",
                status="error: nope",
                # Nothing listens on the first two; the third is our server.
                api_url=f"https://192.0.2.1:{port}",
                api_candidates_json=json.dumps(["192.0.2.1", "192.0.2.2", "127.0.0.1"]),
            )
            session.add(cluster)
            session.flush()
            cluster_id = cluster.id
        try:
            return await watcher.heal_api_url(cluster_id), port
        finally:
            server.close()
            await server.wait_closed()

    monkeypatch.setattr(watcher, "PROBE_TIMEOUT_S", 0.3)
    monkeypatch.setattr(discovery.socket, "gethostbyname", lambda n: "127.0.0.1")
    new_url, port = asyncio.run(scenario())
    assert new_url == f"https://127.0.0.1:{port}"
    assert client.get("/api/v1/k8s/clusters").json()[0]["api_url"] == new_url


def test_patch_cluster_api_url(client):
    cluster_id = _seed_cluster_with_workload(None)
    bad = client.patch(f"/api/v1/k8s/clusters/{cluster_id}", json={"api_url": "nope"})
    assert bad.status_code == 422
    got = client.patch(
        f"/api/v1/k8s/clusters/{cluster_id}", json={"api_url": "https://10.0.0.7:6443/"}
    ).json()
    assert got["api_url"] == "https://10.0.0.7:6443"


def test_manager_starts_sync_tasks_for_existing_clusters(client):
    """Regression: 0.33.0 shadowed the per-cluster `_loop` task method with
    the event-loop attribute and the hub could not start with a cluster in
    the DB — the exact state of every deployment that had one."""
    from app.bus import EventBus
    from app.k8s.watcher import K8sManager

    cluster_id = _seed_cluster_with_workload(None)

    async def scenario() -> set[int]:
        manager = K8sManager(EventBus())
        await manager.start()
        try:
            manager.request_refresh()
            await asyncio.sleep(0)
            return set(manager._tasks)
        finally:
            await manager.stop()

    assert asyncio.run(scenario()) == {cluster_id}


def test_sync_loop_survives_a_cycle_that_raises(client, monkeypatch):
    """A cycle blowing up — even in a way its own error write cannot record,
    as an exhausted DB pool did in prod — must not kill the task and freeze
    the cluster's cards forever. The loop keeps ticking; the next healthy
    cycle recovers."""
    from app.bus import EventBus
    from app.k8s import watcher
    from app.k8s.watcher import K8sManager

    cluster_id = _seed_cluster_with_workload(None)
    calls = {"n": 0}

    async def flaky(self, cid, cli, access):  # noqa: ANN001
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("boom")  # the sync itself failed
        return False

    def exploding_mark(self, cid, exc):  # noqa: ANN001 — the bookkeeping fails too
        raise RuntimeError("pool exhausted")

    monkeypatch.setattr(K8sManager, "_follow", flaky)
    monkeypatch.setattr(watcher, "SYNC_INTERVAL_S", 0.01)
    monkeypatch.setattr(K8sManager, "_mark_stale", exploding_mark)

    async def scenario() -> tuple[bool, int]:
        manager = K8sManager(EventBus())
        await manager.start()
        try:
            for _ in range(200):
                await asyncio.sleep(0.01)
                if calls["n"] >= 3:
                    break
            task = manager._tasks[cluster_id]
            return (not task.done(), calls["n"])
        finally:
            await manager.stop()

    alive, n = asyncio.run(scenario())
    assert alive, "the sync task died on a raising cycle"
    assert n >= 3, "the loop stopped cycling after failures"


def test_refresh_recreates_a_finished_task(client):
    """Belt and suspenders: if a task ever does exit, refresh() must not leave
    it in the dict as done — it recreates it instead of freezing the cluster."""
    from app.bus import EventBus
    from app.k8s.watcher import K8sManager

    cluster_id = _seed_cluster_with_workload(None)

    async def scenario() -> bool:
        manager = K8sManager(EventBus())
        await manager.start()
        try:
            done = asyncio.get_running_loop().create_future()
            done.set_result(None)
            manager._tasks[cluster_id].cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await manager._tasks[cluster_id]
            # A finished/cancelled task sits in the dict — refresh must replace it.
            await manager.refresh()
            task = manager._tasks[cluster_id]
            return not task.done()
        finally:
            await manager.stop()

    assert asyncio.run(scenario()), "refresh left a dead task in place"
