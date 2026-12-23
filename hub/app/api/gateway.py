"""Gateway route feed: hostname → node:port for Docker services.

The k8s side of a homelab is self-routing (Ingress → the gateway's wildcard →
the cluster's ingress controller), but Docker containers have no equivalent:
a bifrost.url label only decorates the dashboard card. These endpoints close
that gap — /gateway/routes is the machine feed a reverse proxy polls to
render vhosts, and /gateway/report is the same analysis with the excluded
containers and their reasons, for the dashboard's Gateway view."""

import asyncio
import json
from urllib.parse import urlparse

from fastapi import APIRouter, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionDep
from app.ingest.handlers import derive_url, merge_override, routable_tcp_ports
from app.metrics.store import HUB_NODE_ID, MetricsStore
from app.models import Container, EndpointCheck, K8sIngress, Node, ServiceOverride, now_ts

router = APIRouter()

NON_HTTP_IMAGE_MARKERS = (
    "mariadb",
    "memcached",
    "mongo",
    "mysql",
    "postgres",
    "rabbitmq",
    "redis",
    "valkey",
)
NON_HTTP_PORTS = {3306, 5432, 5672, 6379, 11211, 27017}


def _endpoint_upstream(checks: list) -> tuple[str, int] | None:
    """(host, port) a gateway can dial, from the first http/tcp check.
    https targets are skipped for now — the generated route proxies plain
    HTTP upstream."""
    for check in checks:
        if check.check_kind == "http":
            parsed = urlparse(check.target)
            if parsed.hostname and parsed.scheme == "http":
                return parsed.hostname, parsed.port or 80
        elif check.check_kind == "tcp":
            host, _, port = check.target.rpartition(":")
            if host and port.isdigit():
                return host, int(port)
    return None


def _withdrawn(node: Node, now: int) -> bool:
    """Whether a node's routes leave the gateway. An endpoint is down the moment its
    checks fail. An agent node gets a grace period: it also reads as offline for the
    seconds a hub restart or an agent self-deploy takes, and its services are fine."""
    if node.status != "offline":
        return False
    if node.kind == "endpoint":
        return True
    # set_node_status stamps last_seen when a node goes offline, and nothing
    # refreshes it until the agent reconnects.
    return node.last_seen is None or now - node.last_seen > settings.gateway_offline_grace_s


def _diagnose(session: Session, domain: str | None) -> tuple[list[dict], list[dict]]:
    """(routes, excluded) over every Docker container. Explicit URLs are
    deliberate and win; derived hostnames yield to k8s Ingresses already
    serving them. First one wins on duplicate hostnames (rows come ordered
    by node and container name)."""
    rows = session.execute(
        select(Container, Node)
        .join(Node, Container.node_id == Node.id)
        .order_by(Node.name, Container.name)
    ).all()
    overrides = {(o.node_id, o.container_name): o for o in session.scalars(select(ServiceOverride))}
    ingress_hosts: set[str] = set()
    for hosts_json in session.scalars(select(K8sIngress.hosts_json)):
        ingress_hosts.update(json.loads(hosts_json or "[]"))

    routes: dict[str, dict] = {}
    excluded: list[dict] = []
    now = now_ts()
    for container, node in rows:
        if _withdrawn(node, now):
            continue
        meta = merge_override(
            json.loads(container.bifrost_meta_json or "{}"),
            overrides.get((container.node_id, container.name)),
        )
        entry = {"container": container.name, "node": node.name}
        explicit = meta.get("url")
        image = (container.image or "").lower()
        published = routable_tcp_ports(
            json.loads(container.ports_json or "[]"), container.network_mode
        )
        port = meta.get("port") or (published[0] if published else None)
        if (
            any(marker in image for marker in NON_HTTP_IMAGE_MARKERS)
            and port is not None
            and int(port) in NON_HTTP_PORTS
        ):
            excluded.append({**entry, "reason": "non_http_service", "detail": container.image})
            continue
        url = explicit or derive_url(container, meta, settings.service_domain)
        if not url:
            if meta.get("expose") is False:
                excluded.append({**entry, "reason": "opted_out"})
            elif not settings.service_domain:
                excluded.append({**entry, "reason": "no_domain"})
            elif len(published) > 1:
                detail = ", ".join(str(p) for p in published)
                excluded.append({**entry, "reason": "ambiguous_ports", "detail": detail})
            else:
                excluded.append({**entry, "reason": "no_ports"})
            continue
        host = urlparse(url).hostname
        if not host:
            excluded.append({**entry, "reason": "bad_url", "detail": url})
            continue
        if not explicit and host in ingress_hosts:
            excluded.append({**entry, "reason": "ingress_conflict", "detail": host})
            continue
        if domain and host != domain and not host.endswith("." + domain):
            excluded.append({**entry, "reason": "outside_domain", "detail": host})
            continue
        if port is None or not str(port).isdigit():
            excluded.append({**entry, "reason": "no_port", "detail": host})
            continue
        if host in routes:
            excluded.append({**entry, "reason": "duplicate_host", "detail": host})
            continue
        path = meta.get("path") or ""
        if path and not path.startswith("/"):
            path = "/" + path
        routes[host] = {
            **entry,
            "host": host,
            "port": int(port),
            "path": path or None,
            "source": "explicit" if explicit else "derived",
            "hide": meta.get("hide") is True,
        }
    for node in session.scalars(select(Node).order_by(Node.name)):
        if _withdrawn(node, now):
            continue
        if node.kind == "endpoint":
            checks = list(
                session.scalars(select(EndpointCheck).where(EndpointCheck.node_id == node.id))
            )
            upstream = _endpoint_upstream(checks)
        elif node.ui_port:
            upstream = (node.name, node.ui_port)
        else:
            upstream = None
        if upstream is None:
            continue
        entry = {"container": node.name, "node": node.name}
        explicit = node.url or None
        host = urlparse(explicit).hostname if explicit else None
        if host is None:
            if not settings.service_domain:
                continue
            host = f"{node.name}.{settings.service_domain}"
            if host in ingress_hosts:
                excluded.append({**entry, "reason": "ingress_conflict", "detail": host})
                continue
        if domain and host != domain and not host.endswith("." + domain):
            continue
        if host in routes:
            excluded.append({**entry, "reason": "duplicate_host", "detail": host})
            continue
        upstream_host, upstream_port = upstream
        routes[host] = {
            "container": node.name,
            "node": upstream_host,
            "host": host,
            "port": upstream_port,
            "path": None,
            "source": "explicit" if explicit else "derived",
            "hide": False,
        }
    return sorted(routes.values(), key=lambda r: r["host"]), excluded


@router.get("/gateway/routes")
def gateway_routes(session: SessionDep, domain: str | None = None) -> list[dict]:
    """The machine feed: stable four-field shape, consumed by gateway
    renderers (see examples/gateway). `domain` keeps only hostnames equal
    to or under it."""
    routes, _ = _diagnose(session, domain)
    return [
        {
            "host": r["host"],
            "node": r["node"],
            "port": r["port"],
            "container": r["container"],
            "path": r["path"],
        }
        for r in routes
    ]


@router.get("/gateway/report")
def gateway_report(session: SessionDep, domain: str | None = None) -> dict:
    """Routing diagnosis for the dashboard: the routes plus every container
    left out and why, and the cluster Ingresses the gateway's wildcard
    already serves — together, the full hostname → backend map."""
    from app.checks import services as service_checks

    routes, excluded = _diagnose(session, domain)
    for route in routes:
        route["check"] = service_checks.results.get(route["host"])
    paused = {t.host for t in service_checks.cluster_hosts(session) if t.paused}
    ingresses = []
    for ingress in session.scalars(select(K8sIngress).order_by(K8sIngress.name)):
        for host in json.loads(ingress.hosts_json or "[]"):
            if domain and host != domain and not host.endswith("." + domain):
                continue
            ingresses.append(
                {
                    "host": host,
                    "namespace": ingress.namespace,
                    "name": ingress.name,
                    "tls": ingress.tls,
                    "check": service_checks.results.get(host),
                    # Scaled to zero on purpose: not probed, not down.
                    "paused": host in paused,
                }
            )
    ingresses.sort(key=lambda i: i["host"])
    return {
        "domain": settings.service_domain,
        "routes": routes,
        "excluded": excluded,
        "ingresses": ingresses,
    }


@router.get("/gateway/history")
async def gateway_history(
    request: Request,
    host: str,
    from_ts: int | None = Query(default=None, alias="from"),
    to_ts: int | None = Query(default=None, alias="to"),
    res: str = Query(default="auto", pattern="^(auto|raw|1m|1h)$"),
) -> dict:
    """How a routed service has answered: the rows of /metrics, for a hostname.
    `up` is 1 or 0 per probe; `latency_ms` has no row for a failed one."""
    from app.checks.services import metric_name

    store: MetricsStore = request.app.state.metrics
    to_ts = to_ts or now_ts()
    from_ts = from_ts or to_ts - 86400
    names = {what: metric_name(host, what) for what in ("latency_ms", "up")}
    used_res, series = await asyncio.to_thread(
        store.query_sync, HUB_NODE_ID, list(names.values()), from_ts, to_ts, res
    )
    return {
        "host": host,
        "from": from_ts,
        "to": to_ts,
        "res": used_res,
        "series": {what: series[name] for what, name in names.items()},
    }
