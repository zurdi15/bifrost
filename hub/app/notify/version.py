"""hub.upgraded: the hub announces its own deploys (it hides its container
from Docker deploy detection, so this is the only announcement)."""

import json

from app.bus import EventBus
from app.config import settings
from app.db import session_scope
from app.models import Setting

KEY = "hub_version"


def check_upgrade(bus: EventBus) -> dict | None:
    """Compare the stored version with the running one; publish and store.
    `dev` never announces nor overwrites a real version."""
    running = settings.hub_version
    if not running or running == "dev":
        return None
    with session_scope() as session:
        row = session.get(Setting, KEY)
        previous = json.loads(row.value_json) if row is not None else None
        if previous == running:
            return None
        if row is None:
            session.add(Setting(key=KEY, value_json=json.dumps(running)))
        else:
            row.value_json = json.dumps(running)
    if not previous:
        return None  # first start with a known version: nothing to compare with
    payload = {"from": previous, "to": running}
    bus.publish("hub.upgraded", payload)
    return payload
