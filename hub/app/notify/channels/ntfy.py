"""ntfy: the rule target is a topic URL (https://ntfy.example/topic).

Published as JSON to the server root (`{topic, title, message, …}`), not with
headers: header values must be ASCII, and Spanish titles are not."""

from urllib.parse import urlsplit, urlunsplit

from app.notify import channels

TAGS = {
    "ok": "white_check_mark",
    "fail": "x",
    "warn": "warning",
    "info": "information_source",
    "ask": "question",
}


def split_topic_url(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    base_path, _, topic = path.rpartition("/")
    if not topic:
        raise ValueError(f"ntfy target needs a topic: {url}")
    return urlunsplit((parts.scheme, parts.netloc, base_path or "/", "", "")), topic


def payload_of(topic: str, view: dict) -> dict:
    payload: dict = {
        "topic": topic,
        "title": view["title"],
        "message": view.get("body") or view["title"],
        "priority": 4 if view.get("channel") == "alerts" else 3,
        "tags": [TAGS.get(view.get("status") or "info", "information_source")],
    }
    if view.get("url"):
        payload["click"] = view["url"]
    return payload


async def send(target: str, view: dict) -> None:
    base, topic = split_topic_url(target)
    async with channels.client() as client:
        response = await client.post(base, json=payload_of(topic, view))
        response.raise_for_status()
