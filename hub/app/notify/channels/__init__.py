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
    """The target is permanently gone: never retry. `event` is a (topic,
    data) the worker publishes, e.g. device.push_gone."""

    def __init__(self, message: str, event: tuple[str, dict] | None = None) -> None:
        super().__init__(message)
        self.event = event


class TooLarge(Exception):
    """The payload is too big for the channel: shrink once and retry."""


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport)


Sender = Callable[[str, dict], Awaitable[None]]


def registry() -> dict[str, Sender]:
    from app.notify.channels import ntfy, telegram, webhook, webpush

    return {
        "telegram": telegram.send,
        "ntfy": ntfy.send,
        "webhook": webhook.send,
        "push": webpush.send,
    }


CHANNELS = ("telegram", "ntfy", "webhook", "push")


async def send(channel: str, target: str, view: dict) -> None:
    sender = registry().get(channel)
    if sender is None:
        raise RuntimeError(f"unknown channel {channel}")
    await sender(target, view)
