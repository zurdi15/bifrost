"""Generic webhook: POST the notification as JSON to the rule's URL."""

from app.notify import channels


def payload_of(view: dict) -> dict:
    return {
        "topic": view.get("topic"),
        "severity": view.get("severity"),
        "status": view.get("status"),
        "category": view.get("category"),
        "ts": view.get("ts"),
        "title": view["title"],
        "body": view.get("body") or "",
        "project": view.get("project"),
        "host": view.get("host"),
        "url": view.get("url"),
        "tag": view.get("tag"),
        "data": view.get("data") or {},
    }


async def send(target: str, view: dict) -> None:
    async with channels.client() as client:
        response = await client.post(target, json=payload_of(view))
        response.raise_for_status()
