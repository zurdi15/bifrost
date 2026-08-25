"""pods/exec over WebSocket (docs/control-plane.md, F14): the v4 channel
protocol — one leading byte per frame: 0 stdin, 1 stdout, 2 stderr, 3 the
exit status as JSON, 4 resize as JSON."""

import asyncio
import contextlib
import json
import ssl
from pathlib import Path
from urllib.parse import urlencode

from websockets.asyncio.client import connect

from app.config import settings
from app.db import session_scope
from app.k8s.client import build_ssl_context, parse_kubeconfig
from app.models import K8sCluster

SUBPROTOCOL = "v4.channel.k8s.io"
STDIN, STDOUT, STDERR, STATUS, RESIZE = 0, 1, 2, 3, 4


def _credentials(cluster: K8sCluster) -> tuple[str, dict, ssl.SSLContext | None]:
    """(api url, headers, ssl context) from whatever the cluster row holds."""
    server = cluster.api_url or ""
    token = cluster.token
    ca_pem, cert_pem, key_pem = cluster.ca_pem, None, None
    content = cluster.kubeconfig_content or (
        Path(cluster.kubeconfig_path).read_text() if cluster.kubeconfig_path else None
    )
    if content:
        parsed = parse_kubeconfig(content)
        server = cluster.api_url or parsed["server"]
        token, ca_pem = parsed["token"], parsed["ca_pem"]
        cert_pem, key_pem = parsed["client_cert_pem"], parsed["client_key_pem"]
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    context: ssl.SSLContext | None = None
    if server.startswith("https://"):
        if cluster.insecure_skip_verify:
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        else:
            context = build_ssl_context(
                ca_pem, cert_pem, key_pem, settings.data_dir / "k8s" / str(cluster.id)
            )
    return server.rstrip("/"), headers, context


def ws_url(api_url: str, namespace: str, pod: str, cmd: list[str], container: str | None) -> str:
    scheme = "wss" if api_url.startswith("https://") else "ws"
    host = api_url.split("://", 1)[1]
    query = [("command", part) for part in cmd]
    if container:
        query.append(("container", container))
    query += [("stdin", "true"), ("stdout", "true"), ("stderr", "true"), ("tty", "true")]
    return f"{scheme}://{host}/api/v1/namespaces/{namespace}/pods/{pod}/exec?{urlencode(query)}"


def exit_code_of(status: bytes) -> int:
    """The channel-3 status message → an exit code."""
    try:
        payload = json.loads(status or b"{}")
    except ValueError:
        return -1
    if payload.get("status") == "Success":
        return 0
    for cause in (payload.get("details") or {}).get("causes") or []:
        if cause.get("reason") == "ExitCode":
            with contextlib.suppress(ValueError, TypeError):
                return int(cause.get("message"))
    return 1


async def run(cluster_id: int, namespace: str, pod: str, session) -> int:  # noqa: ANN001
    with session_scope() as db:
        cluster = db.get(K8sCluster, cluster_id)
        if cluster is None:
            raise LookupError(f"cluster {cluster_id} not found")
        api_url, headers, context = _credentials(cluster)
    url = ws_url(api_url, namespace, pod, session.cmd or ["/bin/sh"], session.container)
    exit_code = -1
    async with connect(
        url,
        subprotocols=[SUBPROTOCOL],
        additional_headers=headers,
        ssl=context,
        max_size=None,
        ping_interval=None,
        open_timeout=15,
    ) as ws:
        session.ready.set()
        await ws.send(bytes([RESIZE]) + _resize(session.cols, session.rows))

        async def writer() -> None:
            while True:
                item = await session.input.get()
                if item is None:
                    return
                if item[0] == "data":
                    await ws.send(bytes([STDIN]) + item[1])
                else:
                    await ws.send(bytes([RESIZE]) + _resize(item[1], item[2]))

        pump = asyncio.create_task(writer())
        try:
            async for message in ws:
                frame = message.encode() if isinstance(message, str) else message
                if not frame:
                    continue
                channel, payload = frame[0], frame[1:]
                if channel in (STDOUT, STDERR):
                    session.emit(payload)
                elif channel == STATUS:
                    exit_code = exit_code_of(payload)
        finally:
            pump.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await pump
    return exit_code


def _resize(cols: int, rows: int) -> bytes:
    return json.dumps({"Width": int(cols), "Height": int(rows)}).encode()
