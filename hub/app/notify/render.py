"""(topic, data, locale) → Rendered: plain text, ready for every channel.

Pure: no DB, no clock beyond formatting a timestamp. The engine enriches the
payload first (notify/enrich.py); tests render payloads directly.
"""

import json
import re
import time
from dataclasses import dataclass, field

from app.config import settings
from app.notify import catalog
from app.notify.messages import locale_module

TITLE_MAX = 200
BODY_MAX = 4000

_PLACEHOLDER = re.compile(r"\{([a-z0-9_:]+)\}")
_OPTIONAL = re.compile(r"\[\[(.*?)\]\]")
_TAG_BAD = re.compile(r"[^A-Za-z0-9:._/-]")
TAG_MAX = 120


def clean_tag(tag: str | None) -> str | None:
    """Tags follow the vocabulary `[A-Za-z0-9:._/-]{1,120}` whoever built them."""
    if not tag:
        return None
    return _TAG_BAD.sub("_", tag)[:TAG_MAX] or None


@dataclass
class Rendered:
    topic: str
    variant: str
    status: str
    category: str
    title: str
    body: str = ""
    project: str | None = None
    host: str | None = None
    url: str | None = None
    tag: str | None = None
    actions: list[dict] = field(default_factory=list)

    @property
    def severity(self) -> str:
        return catalog.severity_of_status(self.status)

    @property
    def channel(self) -> str:
        return catalog.channel_of(self.status, self.category)


def format_duration(seconds: object) -> str | None:
    if not isinstance(seconds, int | float) or isinstance(seconds, bool) or seconds < 0:
        return None
    s = int(seconds)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        m, rest = divmod(s, 60)
        return f"{m} min {rest} s" if rest else f"{m} min"
    h, rest = divmod(s, 3600)
    m = rest // 60
    return f"{h} h {m} min" if m else f"{h} h"


def format_age(seconds: object) -> str | None:
    """Coarser than a duration: hours up to two days, then days."""
    if not isinstance(seconds, int | float) or isinstance(seconds, bool) or seconds < 0:
        return None
    hours = int(seconds) // 3600
    if hours >= 48:
        return f"{hours // 24} d"
    return f"{hours} h" if hours else format_duration(seconds)


def _hhmm(ts: object) -> str | None:
    if not isinstance(ts, int | float) or isinstance(ts, bool) or ts <= 0:
        return None
    return time.strftime("%H:%M", time.localtime(ts))


def image_tag(image: str | None) -> str | None:
    """'ghcr.io/x/app:1.2' → '1.2'; digests and tagless refs → None."""
    if not image:
        return None
    ref = image.split("@", 1)[0]
    last = ref.rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[1] if ":" in last else None


def _scalar(value: object) -> str | None:
    if value is None or isinstance(value, bool | dict | list):
        return None
    text = str(value).strip()
    return text or None


def fields(topic: str, data: dict, fixed: dict[str, str]) -> dict[str, str]:
    """Every placeholder a template may use: the payload's scalars plus the
    derived ones. Missing values are simply absent."""
    out: dict[str, str] = {}
    for key, value in data.items():
        text = _scalar(value)
        if text is not None:
            out[key] = text

    def put(key: str, value: object) -> None:
        text = _scalar(value)
        if text is not None:
            out[key] = text
        else:
            out.pop(key, None)

    put("node", catalog.node_of(data))
    cluster = data.get("cluster") or (
        f"#{data['cluster_id']}" if data.get("cluster_id") is not None else None
    )
    put("cluster", cluster)
    put("hh:mm", _hhmm(data.get("node_last_seen") or data.get("last_seen")))
    put("duration", format_duration(data.get("duration_s")))
    put("rev7", (data.get("to_revision") or "")[:7])
    put("sha7", (data.get("sha") or "")[:7])

    if topic == "k8s.stale":
        error = str(data.get("error") or "")
        put("error", error.removeprefix("error: ") if error else None)
    elif topic == "disk.updated":
        failed = [d for d in data.get("disks") or [] if d.get("smart_status") == "failed"]
        put("serial", ", ".join(str(d.get("serial")) for d in failed if d.get("serial")))
        put("model", failed[0].get("model") if failed else None)
    elif topic == "endpoint.status":
        if data.get("status") is None:
            put("no_answer", fixed["no_answer"])
    elif topic.startswith("backup."):
        put("late", format_age(data.get("late_s")))
        put("success_age", format_age(data.get("success_age_s")))
    elif topic.startswith("action."):
        put("label", data.get("label") or data.get("kind"))
    elif topic.startswith("deploy."):
        images = [i for i in data.get("images") or [] if isinstance(i, dict)]
        if images:
            extra = f" +{len(images) - 1}" if len(images) > 1 else ""
            put("image", f"{images[0].get('to')}{extra}" if images[0].get("to") else None)
            if data.get("images_before_unknown"):
                put("from_tag", fixed["restart_edge"])
            else:
                put("from_tag", image_tag(images[0].get("from")))
        if data.get("source") == "docker":
            put("from_tag", image_tag(data.get("from_image")))
            put("version", data.get("version") or image_tag(data.get("to_image")))
    return out


def _fill(template: str, values: dict[str, str]) -> str | None:
    """Optional segments first (dropped alone), then the line itself (None
    when a required field is missing)."""

    def optional(match: re.Match) -> str:
        segment = match.group(1)
        if all(k in values for k in _PLACEHOLDER.findall(segment)):
            return _PLACEHOLDER.sub(lambda m: values[m.group(1)], segment)
        return ""

    line = _OPTIONAL.sub(optional, template)
    if not all(k in values for k in _PLACEHOLDER.findall(line)):
        return None
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], line)


def one_line(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def render(topic: str, data: dict, locale: str | None = None) -> Rendered | None:
    """None when the topic is not in the catalogue or this payload is not
    worth a notification (its variant is None)."""
    spec = catalog.get(topic)
    if spec is None:
        return None
    variant = spec.variant(data)
    if variant is None:
        return None
    messages = locale_module(locale or settings.notify_locale)
    title_tpl, body_tpls = messages.MESSAGES[(topic, variant)]
    values = fields(topic, data, messages.FIXED)
    unknown = messages.WORDS["unknown"]
    title = _PLACEHOLDER.sub(
        lambda m: values.get(m.group(1), unknown), _OPTIONAL.sub("", title_tpl)
    )
    lines = [line for t in body_tpls if (line := _fill(t, values)) is not None]
    body = "\n".join(lines)
    route = spec.route(data)
    base = settings.public_base
    return Rendered(
        topic=topic,
        variant=variant,
        status=spec.statuses[variant],
        category=spec.category,
        title=one_line(title, TITLE_MAX),
        body=body[:BODY_MAX],
        project=_scalar(spec.project(data)),
        host=_scalar(spec.host(data)),
        url=f"{base}{route}" if base and route else None,
        tag=clean_tag(_scalar(spec.tag(data))),
        actions=spec.actions(data, messages.WORDS),
    )


def compact_json(data: dict, limit: int = 300) -> str:
    return json.dumps(data, separators=(",", ":"), default=str)[:limit]
