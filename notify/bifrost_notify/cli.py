#!/usr/bin/env python3
"""bifrost-notify — send one notification to a Bifrost hub from any agent or script.

It lands in the hub's inbox and, through the hub's alert rules, on the phones
running the Bifrost app (POST /api/v1/notify, docs/notifications.md F18).

Standalone: only the Python standard library, so this single file can be
copied anywhere and run with the system ``python3``. The hub URL and a
producer token (``bfp_…``, Settings → Access → Tokens) come from the
environment or from a ``KEY=VALUE`` file (see :func:`load_config`).
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

__version__ = "0.1.0"

STATUSES = ("ok", "fail", "warn", "info", "ask")
CATEGORIES = ("agent", "deploy", "system")
DEFAULT_TITLES = {
    "ok": "Task finished",
    "fail": "Task failed",
    "warn": "Warning",
    "info": "Info",
    "ask": "Your answer is needed",
}
# The hub's limits (hub/app/api/notify_ingest.py).
TITLE_MAX = 200
BODY_MAX = 4000
NAME_MAX = 80
SEND_ATTEMPTS = 2
TIMEOUT = 15

CONFIG_FILE = "~/.config/bifrost-notify/notify.env"


class NotifyError(Exception):
    """Anything that stops the notification from going out; the text is user-facing."""


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("\"'")
    return values


def load_config(env: dict[str, str] | None = None) -> tuple[str, str]:
    """``(hub_url, token)`` from BIFROST_URL / BIFROST_NOTIFY_TOKEN, else from the
    file named by BIFROST_NOTIFY_ENV, else from ~/.config/bifrost-notify/notify.env."""
    env = os.environ if env is None else env
    url = env.get("BIFROST_URL", "")
    token = env.get("BIFROST_NOTIFY_TOKEN", "")
    candidates = [c for c in (env.get("BIFROST_NOTIFY_ENV"), CONFIG_FILE) if c]
    for candidate in candidates:
        if url and token:
            break
        path = Path(candidate).expanduser()
        if path.is_file():
            values = parse_env_file(path)
            url = url or values.get("BIFROST_URL", "")
            token = token or values.get("BIFROST_NOTIFY_TOKEN", "")
    if url and token:
        return url.rstrip("/"), token
    missing = ", ".join(
        name for name, value in (("BIFROST_URL", url), ("BIFROST_NOTIFY_TOKEN", token)) if not value
    )
    raise NotifyError(
        f"missing {missing}. Run `bifrost-notify-setup --url … --token bfp_…`, export the "
        f"variables, or write them in one of: {' | '.join(candidates)}"
    )


def project_name() -> str:
    try:
        root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if root.returncode == 0 and root.stdout.strip():
            return Path(root.stdout.strip()).name
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.cwd().name


def _cut(text: str, limit: int, marker: str = "…") -> str:
    return text if len(text) <= limit else text[: limit - len(marker)] + marker


def build(
    body: str = "",
    status: str = "ok",
    title: str | None = None,
    project: str | None = None,
    host: str | None = None,
    url: str | None = None,
    tag: str | None = None,
    category: str = "agent",
    context: bool = True,
) -> dict:
    """The JSON the hub takes. Fits its limits instead of letting it answer 422."""
    if status not in STATUSES:
        raise NotifyError(f"status must be one of {', '.join(STATUSES)}")
    if category not in CATEGORIES:
        raise NotifyError(f"category must be one of {', '.join(CATEGORIES)}")
    headline = " ".join((title or DEFAULT_TITLES[status]).split())  # one line
    payload: dict = {
        "title": _cut(headline, TITLE_MAX),
        "status": status,
        "category": category,
    }
    body = body.replace("\r", "").strip()
    if body:
        payload["body"] = _cut(body, BODY_MAX, "\n… (truncated)")
    if context:
        payload["project"] = _cut(project or project_name(), NAME_MAX)
        payload["host"] = _cut(host or socket.gethostname(), NAME_MAX)
    if url:
        payload["url"] = url
    if tag:
        payload["tag"] = tag
    return payload


def send(hub_url: str, token: str, payload: dict, key: str | None = None) -> dict:
    """POST the payload to the hub; retries once on network errors. Returns
    the hub's answer ({"id", "url"})."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": f"bifrost-notify/{__version__}",
    }
    if key:
        headers["Idempotency-Key"] = key[:64]
    request = urllib.request.Request(
        f"{hub_url}/api/v1/notify", data=json.dumps(payload).encode(), headers=headers
    )
    last_error: Exception | None = None
    for attempt in range(SEND_ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            reason = {
                401: "the hub rejected the token (missing, wrong or revoked)",
                403: "this token may not notify (it needs the notify scope)",
                429: f"too many notifications, retry after {exc.headers.get('Retry-After')} s",
            }.get(exc.code, detail)
            raise NotifyError(f"hub answered {exc.code}: {reason}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = exc
            if attempt + 1 < SEND_ATTEMPTS:
                time.sleep(2)
    raise NotifyError(f"could not reach the hub at {hub_url}: {last_error}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="bifrost-notify",
        description="Send a notification to a Bifrost hub (agents use it to report results).",
        epilog='example: bifrost-notify -s ok -t "immich 1.140 desplegado" "Imagen desplegada. HTTP 200."',
    )
    parser.add_argument(
        "message", nargs="*", help="body; omit it (or pass '-') to read it from stdin"
    )
    parser.add_argument(
        "-s", "--status", choices=STATUSES, default="ok", help="how it went (default: ok)"
    )
    parser.add_argument("-t", "--title", help="one-line headline")
    parser.add_argument("-p", "--project", help="project (default: the git repo or the cwd name)")
    parser.add_argument(
        "-H", "--host", help="host (default: this machine; pass the deploy target when it matters)"
    )
    parser.add_argument("-u", "--url", help="a link to open from the notification (http/https)")
    parser.add_argument("--tag", help="threads notifications about the same thing (deploy:app:1.2)")
    parser.add_argument(
        "-c", "--category", choices=CATEGORIES, default="agent", help="default: agent"
    )
    parser.add_argument("-k", "--key", help="Idempotency-Key: the same key twice sends once")
    parser.add_argument("--no-context", action="store_true", help="send no project or host")
    parser.add_argument(
        "--dry-run", action="store_true", help="print the JSON instead of sending it"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.message or args.message == ["-"]:
        body = "" if sys.stdin.isatty() else sys.stdin.read()
    else:
        body = " ".join(args.message)
    if not body.strip() and not args.title:
        print("bifrost-notify: nothing to send (give a body, stdin or --title)", file=sys.stderr)
        return 2
    try:
        payload = build(
            body,
            status=args.status,
            title=args.title,
            project=args.project,
            host=args.host,
            url=args.url,
            tag=args.tag,
            category=args.category,
            context=not args.no_context,
        )
        if args.dry_run:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        hub_url, token = load_config()
        answer = send(hub_url, token, payload, key=args.key)
    except NotifyError as exc:
        print(f"bifrost-notify: {exc}", file=sys.stderr)
        return 1
    print(f"bifrost-notify: sent {answer.get('url') or answer.get('id', '')}".rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
