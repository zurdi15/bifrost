"""Plays the phone for Web Push (F19), no Android needed (dev-only).

    docker run --rm -p 8081:80 binwiederhier/ntfy serve
    uv run python scripts/push_probe.py                    # dev hub on :8000
    uv run python scripts/push_probe.py --real             # through ntfy.sh
    uv run python scripts/push_probe.py --hub https://hub.example --token bfd_…

Registers an ntfy topic as its UnifiedPush endpoint, asks the hub for a test
push, and decrypts what ntfy relays with its own private key. Without
--token it mints a device with the CLI against the dev data dir. Revoke a
probe device on a real hub afterwards: push rules with target * reach it.

If ntfy's handling of `?up=1` differs in the version you run, adjust this
probe, not the hub: the hub only speaks Web Push.
"""

import argparse
import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import http_ece
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

HUB_DIR = Path(__file__).resolve().parent.parent


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def mint_device() -> str:
    out = subprocess.run(
        [sys.executable, "-m", "app.cli", "device", "create", "--name", "probe", "--owner", "dev"],
        cwd=HUB_DIR,
        capture_output=True,
        text=True,
        check=True,
        env=os.environ,
    )
    print(out.stderr.strip(), file=sys.stderr)
    return out.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--hub", default="http://localhost:8000")
    parser.add_argument("--token", help="a bfd_ token (default: mint one with the CLI)")
    parser.add_argument("--ntfy", default="http://localhost:8081")
    parser.add_argument("--real", action="store_true", help="relay through https://ntfy.sh")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()
    ntfy = "https://ntfy.sh" if args.real else args.ntfy.rstrip("/")
    token = args.token or mint_device()
    hub = httpx.Client(
        base_url=args.hub.rstrip("/") + "/api/v1",
        headers={"Authorization": f"Bearer {token}"},
        timeout=15,
    )

    key = ec.generate_private_key(ec.SECP256R1())
    auth = secrets.token_bytes(16)
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    # ntfy treats only "up" + 12 characters as a UnifiedPush topic (rate-limited
    # to its subscriber); any other name answers 507 on ntfy.sh.
    topic = f"up{secrets.token_hex(6)}"
    endpoint = f"{ntfy}/{topic}?up=1"

    got: list[dict] = []
    ready = threading.Event()
    done = threading.Event()

    def listen(address: str | None) -> None:
        url, extensions, headers = f"{ntfy}/{topic}/json", {}, {}
        parts = urlsplit(ntfy)
        if address is not None:  # one front of the relay, TLS still for its name
            host = f"[{address}]" if ":" in address else address
            url = f"{parts.scheme}://{host}:{parts.port or 443}/{topic}/json"
            extensions = {"sni_hostname": parts.hostname}
            headers = {"Host": parts.hostname}
        try:
            with httpx.Client(timeout=args.timeout + 5) as http:
                request = http.build_request("GET", url, headers=headers, extensions=extensions)
                stream = http.send(request, stream=True)
                for line in stream.iter_lines():
                    if not line:
                        continue
                    message = json.loads(line)
                    if message.get("event") == "open":
                        ready.set()
                    elif message.get("event") == "message":
                        got.append(message)
                        done.set()
                        return
        except httpx.HTTPError:
            pass  # another front may still work

    # A relay behind several addresses may only bind the UnifiedPush topic to
    # its subscriber on some of them (ntfy.sh does: the hub's publish then
    # gets 507). Subscribing through each address covers whichever it hits.
    fronts: list[str | None] = [None]
    if urlsplit(ntfy).scheme == "https":
        infos = socket.getaddrinfo(urlsplit(ntfy).hostname, 443, proto=socket.IPPROTO_TCP)
        fronts = sorted({info[4][0] for info in infos})
    for address in fronts:
        threading.Thread(target=listen, args=(address,), daemon=True).start()
    if not ready.wait(10):
        print(f"could not subscribe to {ntfy}/{topic}", file=sys.stderr)
        return 1
    time.sleep(2)  # let every front finish binding

    response = hub.put(
        "/devices/me/push", json={"endpoint": endpoint, "p256dh": b64u(public), "auth": b64u(auth)}
    )
    response.raise_for_status()
    print(f"registered {ntfy}/{topic} as the push endpoint", file=sys.stderr)
    hub.post("/devices/me/test").raise_for_status()

    if not done.wait(args.timeout):
        print(f"no push within {args.timeout:.0f}s", file=sys.stderr)
        return 1
    message = got[0]
    body = message.get("message", "")
    raw = base64.b64decode(body) if message.get("encoding") == "base64" else body.encode()
    payload = json.loads(http_ece.decrypt(raw, private_key=key, auth_secret=auth))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    hub.delete("/devices/me/push")
    return 0


if __name__ == "__main__":
    sys.exit(main())
