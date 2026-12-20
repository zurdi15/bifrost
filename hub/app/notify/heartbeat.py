"""Dead-man's switch: GET BIFROST_HEARTBEAT_URL every interval. It reports
the process, not health — a dead hub, host or network all stop the pings,
and the external service alerts by a path that does not need the hub."""

import asyncio
import logging

from app.config import settings
from app.notify import channels

logger = logging.getLogger("bifrost.heartbeat")

TIMEOUT_S = 10.0
MIN_INTERVAL_S = 5.0


async def ping_once() -> None:
    async with channels.client() as client:
        response = await client.get(settings.heartbeat_url, timeout=TIMEOUT_S)
        response.raise_for_status()


async def heartbeat_loop() -> None:
    if not settings.heartbeat_url:
        return
    failing = False
    while True:
        try:
            await ping_once()
            if failing:
                logger.info("heartbeat ping works again")
            failing = False
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — never raise, one warning per streak
            if not failing:
                logger.warning("heartbeat ping failed: %s", exc)
            failing = True
        await asyncio.sleep(max(MIN_INTERVAL_S, settings.heartbeat_ping_interval_s))
