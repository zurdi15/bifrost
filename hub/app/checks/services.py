"""Reachability of every gateway-routed URL, probed the way a user reaches
it: through the gateway, TLS included.

The latest results live in memory and are re-probed every sweep; each one also
lands in metrics history (http.<host>.up, http.<host>.latency_ms). ok/fail
transitions publish endpoint.status events (the alert engine forwards them
like any other event), and certificate expiry rides along with a one-shot
warning when it crosses the threshold."""

import asyncio
import logging
import socket
import ssl
import time

import httpx

from app.bus import EventBus
from app.db import session_scope
from app.metrics.store import HUB_NODE_ID, MetricsStore

logger = logging.getLogger("bifrost.checks")

CHECK_INTERVAL_S = 60
CERT_WARN_DAYS = 14

# host → {ok, status, latency_ms, cert_days, checked_at}
results: dict[str, dict] = {}

# Injectable for tests; also disables the real-socket cert probe.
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


async def probe(url: str) -> tuple[bool, int | None, float | None]:
    start = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=10, transport=transport) as client:
            response = await client.get(url)
        latency = (time.monotonic() - start) * 1000
        return _reachable(response.status_code), response.status_code, latency
    except httpx.HTTPError:
        return False, None, None


def cert_days_left(host: str, port: int = 443) -> int | None:
    try:
        context = ssl.create_default_context()
        with (
            socket.create_connection((host, port), timeout=5) as sock,
            context.wrap_socket(sock, server_hostname=host) as tls,
        ):
            cert = tls.getpeercert()
        expires = ssl.cert_time_to_seconds(cert["notAfter"])
        return int((expires - time.time()) // 86400)
    except Exception:
        return None


async def sweep_once(bus: EventBus, metrics: MetricsStore | None = None) -> None:
    from app.api.gateway import _diagnose  # runtime import — avoids a cycle

    with session_scope() as session:
        routes, _ = _diagnose(session, None)
    hosts = [r["host"] for r in routes]
    for host in hosts:
        ok, status, latency = await probe(f"https://{host}/")
        cert = None if transport is not None else await asyncio.to_thread(cert_days_left, host)
        previous = results.get(host)
        results[host] = {
            "ok": ok,
            "status": status,
            "latency_ms": round(latency, 1) if latency is not None else None,
            "cert_days": cert,
            "checked_at": int(time.time()),
        }
        if metrics is not None:
            samples = [(metric_name(host, "up"), float(ok))]
            # A failing service has no latency worth charting: a gap says it.
            if ok and latency is not None:
                samples.append((metric_name(host, "latency_ms"), latency))
            metrics.enqueue(HUB_NODE_ID, results[host]["checked_at"], samples)
        if previous is not None and previous["ok"] != ok:
            bus.publish(
                "endpoint.status", {"host": host, "ok": ok, "status": status, "kind": "service"}
            )
        crossed = previous is None or (previous.get("cert_days") or 10**6) > CERT_WARN_DAYS
        if cert is not None and cert <= CERT_WARN_DAYS and crossed:
            bus.publish(
                "endpoint.status", {"host": host, "ok": ok, "kind": "cert", "cert_days": cert}
            )
    for gone in set(results) - set(hosts):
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
