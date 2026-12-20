"""Delivery channels: one `async send(target, view)` each. A view is the
notification as a plain dict (inbox.view_of). Senders raise on failure;
`Gone` means the target will never accept again (a dead push subscription).
"""

from collections.abc import Awaitable, Callable

import httpx

# Injectable for tests (httpx.MockTransport).
transport: httpx.AsyncBaseTransport | None = None

TIMEOUT_S = 10.0


class Gone(Exception):
    """The target is permanently gone: never retry."""


class TooLarge(Exception):
    """The payload is too big for the channel: shrink once and retry."""


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport)


Sender = Callable[[str, dict], Awaitable[None]]


def registry() -> dict[str, Sender]:
    from app.notify.channels import ntfy, telegram, webhook

    return {"telegram": telegram.send, "ntfy": ntfy.send, "webhook": webhook.send}


CHANNELS = ("telegram", "ntfy", "webhook")


async def send(channel: str, target: str, view: dict) -> None:
    sender = registry().get(channel)
    if sender is None:
        raise RuntimeError(f"unknown channel {channel}")
    await sender(target, view)
