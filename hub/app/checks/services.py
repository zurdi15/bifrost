"""Reachability of everything the gateway serves, probed the way a user
reaches it: through the gateway, TLS included. Docker routes and the
clusters' Ingresses alike.

The latest results live in memory and are re-probed every sweep; each one also
lands in metrics history (http.<host>.up, http.<host>.latency_ms). ok/fail
transitions publish endpoint.status events (the alert engine forwards them
like any other event), and certificate expiry rides along with a one-shot
warning when it crosses the threshold.

A cluster's services come and go for good reasons, so theirs is news only
when nothing else explains it (`ClusterWatch`): scaled to zero is paused, not
down; a workload that is not ready speaks for itself (k8s.workload.failing),
and so does a cluster that stopped answering (k8s.stale)."""

import asyncio
import json
import logging
import ssl
import time
from dataclasses import dataclass, field

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bus import EventBus
from app.db import session_scope
from app.metrics.store import HUB_NODE_ID, MetricsStore
from app.models import K8sCluster, K8sIngress, K8sWorkload, NotifyState

logger = logging.getLogger("bifrost.checks")

CHECK_INTERVAL_S = 60
CERT_WARN_DAYS = 14
CONCURRENCY = 8
# A cluster service must fail this many sweeps in a row to be down.
CLUSTER_FAILS = 3
# From this many on, a cluster with every service down is one piece of news.
CLUSTER_WHOLE = 3

# host → {ok, status, latency_ms, cert_days, checked_at}
results: dict[str, dict] = {}
# Certificates (by serial) already warned about: a wildcard serves many hosts.
_cert_said: set[str] = set()

# Injectable for tests.
transport: httpx.AsyncBaseTransport | None = None


def metric_name(host: str, what: str) -> str:
    return f"http.{host}.{what}"


def _reachable(status: int) -> bool:
    """A routed service answering its own root with 4xx is not reachable: a 404
    is what a gateway serves when no vhost matches (the route never rendered,
    or it points nowhere), and that must read as DOWN — treating it as "up"
    once hid a fleet-wide gateway outage for weeks. 401/403 are real answers
    from a service that simply wants credentials."""
    return status < 400 or status in (401, 403)


@dataclass
class Cert:
    days: int
    serial: str
    name: str  # the host, or the wildcard that covers it


@dataclass
class Probe:
    ok: bool
    status: int | None = None
    latency_ms: float | None = None
    cert: Cert | None = None


def read_cert(peer: dict | None, host: str) -> Cert | None:
    """What ssl's getpeercert() says, in our terms."""
    if not peer or "notAfter" not in peer:
        return None
    names = [value for kind, value in peer.get("subjectAltName", ()) if kind == "DNS"]
    wildcard = "*." + host.partition(".")[2]
    return Cert(
        days=int((ssl.cert_time_to_seconds(peer["notAfter"]) - time.time()) // 86400),
        serial=str(peer.get("serialNumber") or peer["notAfter"]),
        name=wildcard if host not in names and wildcard in names else host,
    )


async def probe(client: httpx.AsyncClient, url: str) -> Probe:
    """Until the headers arrive: the body is not worth downloading every minute."""
    start = time.monotonic()
    try:
        async with client.stream("GET", url) as response:
            latency = (time.monotonic() - start) * 1000
            stream = response.extensions.get("network_stream")
            tls = stream.get_extra_info("ssl_object") if stream is not None else None
            return Probe(
                ok=_reachable(response.status_code),
                status=response.status_code,
                latency_ms=latency,
                cert=read_cert(tls.getpeercert(), response.url.host) if tls else None,
            )
    except httpx.HTTPError:
        return Probe(ok=False)


@dataclass
class ClusterHost:
    """A hostname a cluster's Ingresses serve, and the state of what is behind."""

    host: str
    url: str
    cluster_id: int
    paused: bool = False  # everything behind it is scaled to zero
    settled: bool = True  # nothing else explains a failure


def cluster_hosts(session: Session) -> list[ClusterHost]:
    from app.k8s.watcher import is_stale  # runtime import — avoids a cycle

    clusters = {
        c.id: is_stale(c) or c.status != "ok"
        for c in session.scalars(select(K8sCluster).where(K8sCluster.enabled.is_(True)))
    }
    replicas: dict[tuple[int, str, str], list[tuple[int, int]]] = {}
    for w in session.scalars(select(K8sWorkload)):
        replicas.setdefault((w.cluster_id, w.namespace, w.name), []).append(
            (w.replicas_desired or 0, w.replicas_ready or 0)
        )
    # One hostname may be split over several Ingresses, one per path.
    behind: dict[str, list[tuple[int, int]]] = {}
    out: dict[str, ClusterHost] = {}
    for ingress in session.scalars(select(K8sIngress).order_by(K8sIngress.id)):
        if ingress.cluster_id not in clusters:
            continue
        names = {ingress.name, *json.loads(ingress.backends_json or "[]")}
        counts = [
            pair
            for name in names
            for pair in replicas.get((ingress.cluster_id, ingress.namespace, name), [])
        ]
        for host in json.loads(ingress.hosts_json or "[]"):
            if not host or "*" in host:
                continue
            behind.setdefault(host, []).extend(counts)
            scheme = "https" if ingress.tls else "http"
            out.setdefault(host, ClusterHost(host, f"{scheme}://{host}/", ingress.cluster_id))
    for host, target in out.items():
        counts = behind[host]
        unreachable = clusters[target.cluster_id]
        target.paused = bool(counts) and not unreachable and all(want == 0 for want, _ in counts)
        target.settled = not unreachable and all(ready >= want for want, ready in counts)
    return list(out.values())


@dataclass
class ClusterWatch:
    """Which cluster services are down, as far as anyone has been told."""

    fails: dict[str, int] = field(default_factory=dict)
    seen_up: set[str] = field(default_factory=set)
    down: set[str] = field(default_factory=set)
    whole: set[int] = field(default_factory=set)
    loaded: bool = False

    def load(self, session: Session) -> None:
        """What was down when the hub last stopped: its recovery is still owed."""
        if self.loaded:
            return
        self.loaded = True
        for state in session.scalars(
            select(NotifyState).where(
                NotifyState.topic == "endpoint.status", NotifyState.status == "fail"
            )
        ):
            kind, _, subject = state.tag.partition(":")
            if kind == "endpoint":
                self.down.add(subject)
            elif kind == "ingress" and subject.isdigit():
                self.whole.add(int(subject))

    def judge(self, targets: list[ClusterHost], probes: dict[str, Probe]) -> list[dict]:
        """The events this sweep is worth."""
        events: list[dict] = []
        by_cluster: dict[int, list[ClusterHost]] = {}
        for target in targets:
            if target.paused:
                self.fails.pop(target.host, None)
                continue
            found = probes[target.host]
            if found.ok:
                self.fails.pop(target.host, None)
                self.seen_up.add(target.host)
            elif target.settled:
                self.fails[target.host] = self.fails.get(target.host, 0) + 1
            else:
                self.fails.pop(target.host, None)
            if target.settled or found.ok:
                by_cluster.setdefault(target.cluster_id, []).append(target)

        for cluster_id, hosts in by_cluster.items():
            failing = [h for h in hosts if self.fails.get(h.host, 0) >= CLUSTER_FAILS]
            answering = any(probes[h.host].ok for h in hosts)
            if not answering and len(hosts) >= CLUSTER_WHOLE:
                if (
                    len(failing) == len(hosts)
                    and cluster_id not in self.whole
                    and any(h.host in self.seen_up for h in hosts)
                ):
                    self.whole.add(cluster_id)
                    events.append(
                        {
                            "kind": "ingress",
                            "cluster_id": cluster_id,
                            "ok": False,
                            "count": len(hosts),
                        }
                    )
                continue
            if answering and cluster_id in self.whole:
                self.whole.discard(cluster_id)
                events.append({"kind": "ingress", "cluster_id": cluster_id, "ok": True})
            for target in hosts:
                host, found = target.host, probes[target.host]
                if found.ok and host in self.down:
                    self.down.discard(host)
                elif target in failing and host in self.seen_up and host not in self.down:
                    # One that never answered is a route to finish, not an outage.
                    self.down.add(host)
                else:
                    continue
                events.append(
                    {"host": host, "ok": found.ok, "status": found.status, "kind": "service"}
                )

        hosts = {t.host for t in targets}
        for gone in set(self.fails) - hosts:
            self.fails.pop(gone)
        self.seen_up &= hosts
        return events


cluster_watch = ClusterWatch()


def reset() -> None:
    """Forget everything (tests)."""
    global cluster_watch
    results.clear()
    _cert_said.clear()
    cluster_watch = ClusterWatch()


async def sweep_once(bus: EventBus, metrics: MetricsStore | None = None) -> None:
    from app.api.gateway import _diagnose  # runtime import — avoids a cycle

    with session_scope() as session:
        routes, _ = _diagnose(session, None)
        docker = [r["host"] for r in routes]
        clustered = [t for t in cluster_hosts(session) if t.host not in docker]
        cluster_watch.load(session)
    urls = {host: f"https://{host}/" for host in docker}
    urls.update({t.host: t.url for t in clustered if not t.paused})

    gate = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(timeout=10, transport=transport) as client:

        async def one(url: str) -> Probe:
            async with gate:
                return await probe(client, url)

        probes = dict(zip(urls, await asyncio.gather(*map(one, urls.values())), strict=True))

    for host, found in probes.items():
        previous = results.get(host)
        results[host] = {
            "ok": found.ok,
            "status": found.status,
            "latency_ms": round(found.latency_ms, 1) if found.latency_ms is not None else None,
            "cert_days": found.cert.days if found.cert else None,
            "checked_at": int(time.time()),
        }
        if metrics is not None:
            samples = [(metric_name(host, "up"), float(found.ok))]
            # A failing service has no latency worth charting: a gap says it.
            if found.ok and found.latency_ms is not None:
                samples.append((metric_name(host, "latency_ms"), found.latency_ms))
            metrics.enqueue(HUB_NODE_ID, results[host]["checked_at"], samples)
        # First sight is the baseline — unless its outage was already told.
        if previous is not None:
            changed = previous["ok"] != found.ok
        else:
            changed = found.ok and host in cluster_watch.down
        if host in docker and changed:
            bus.publish(
                "endpoint.status",
                {"host": host, "ok": found.ok, "status": found.status, "kind": "service"},
            )
        cert = found.cert
        if cert is not None and cert.days <= CERT_WARN_DAYS and cert.serial not in _cert_said:
            _cert_said.add(cert.serial)
            bus.publish(
                "endpoint.status",
                {
                    "host": cert.name,
                    "ok": found.ok,
                    "kind": "cert",
                    "cert_days": cert.days,
                    "serial": cert.serial,
                },
            )
    for event in cluster_watch.judge(clustered, probes):
        bus.publish("endpoint.status", event)
    for gone in set(results) - set(probes):
        results.pop(gone, None)


async def service_checks(bus: EventBus, metrics: MetricsStore) -> None:
    while True:
        try:
            await sweep_once(bus, metrics)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("service check sweep failed")
        await asyncio.sleep(CHECK_INTERVAL_S)
