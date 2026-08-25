"""Compatibility shim: the image update watch moved to app.registry (F11).
`results` mirrors the old "image ref → newest tag" view for anything still
reading it; new code asks `registry.latest_for`."""

from app.registry import policies, sweep
from app.registry.sweep import INTERVAL_S, STARTUP_DELAY_S, registry_watch, sweep_once  # noqa: F401
from app.registry.tags import split_image  # noqa: F401


class _Results(dict):
    """image ref → newest allowed tag, derived on read."""

    def get(self, ref, default=None):  # noqa: ANN001
        from app.registry import latest_for

        tag, kind = latest_for(ref, "*")
        return tag if kind and kind != "digest" else default


results = _Results()
update_watch = registry_watch
__all__ = ["policies", "results", "split_image", "sweep", "sweep_once", "update_watch"]
