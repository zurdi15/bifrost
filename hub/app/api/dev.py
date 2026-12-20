"""Dev-only endpoints, registered only with BIFROST_DEV=1: publish any topic
on the bus, as scripts/dev_notify.py does to exercise the catalogue."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

router = APIRouter()


class PublishBody(BaseModel):
    topic: str
    data: dict = {}


@router.post("/dev/publish")
def publish(body: PublishBody, request: Request) -> dict:
    event = request.app.state.bus.publish(body.topic, body.data)
    return {"seq": event.seq}

