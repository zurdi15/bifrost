"""Web Push end to end on the wire format (F19): a fake phone (P-256 key pair
and auth secret) gets a push through the hub's real send path; the test
decrypts the aes128gcm record and checks the VAPID JWT against the hub's key."""

import asyncio
import base64
import json
import os
import time

import http_ece
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from app.config import settings
from app.db import session_scope
from app.models import Device
from app.notify import vapid
from app.notify.channels import webpush
from tests.authutil import make_token


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Phone:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)

    @property
    def p256dh(self) -> str:
        raw = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return b64u(raw)

    def decrypt(self, body: bytes) -> dict:
        plain = http_ece.decrypt(body, private_key=self.key, auth_secret=self.auth)
        return json.loads(plain)


def register(phone: Phone, endpoint: str = "https://push.example/up/abc") -> int:
    token_id, _ = make_token("device", "Pixel 8", owner_name="alice", owner_sub="sub-alice")
    with session_scope() as session:
        row = Device(
            token_id=token_id,
            platform="android",
            push_endpoint=endpoint,
            push_p256dh=phone.p256dh,
            push_auth=b64u(phone.auth),
            push_state="ok",
            push_updated_at=int(time.time()),
        )
        session.add(row)
        session.flush()
        return row.id


class Wire:
    """Stands in for requests.post inside pywebpush: records what would go out."""

    def __init__(self, status: int = 201) -> None:
        self.status = status
        self.calls: list[dict] = []

    def post(self, url, data=None, headers=None, timeout=None):  # noqa: ANN001
        self.calls.append({"url": url, "data": data, "headers": dict(headers or {})})

        class Response:
            status_code = self.status
            text = ""
            headers: dict = {}

        return Response()


@pytest.fixture
def wire(monkeypatch):
    import pywebpush

    w = Wire()
    monkeypatch.setattr(pywebpush, "requests", w)
    return w


def test_the_phone_decrypts_what_the_hub_sends(client, wire):
    phone = Phone()
    device_id = register(phone)
    view = {
        "id": 42,
        "ts": 1766234567,
        "topic": "deploy.finished",
        "status": "ok",
        "category": "deploy",
        "channel": "deploys",
        "title": "berserk 0.44.0 desplegado",
        "body": "Imagen …",
        "project": "berserk",
        "host": "k3s-1",
        "tag": "deploy:berserk:0.44.0",
        "url": "https://hub.example/inbox/42",
        "actions": [{"id": "rollback", "label": "Revertir", "kind": "x"}],
    }
    asyncio.run(webpush.send(str(device_id), view))

    [call] = wire.calls
    assert call["url"] == "https://push.example/up/abc"
    headers = {k.lower(): v for k, v in call["headers"].items()}
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["ttl"] == "43200" and headers["urgency"] == "normal"
    assert headers["topic"] == webpush.topic_of("deploy:berserk:0.44.0")
    payload = phone.decrypt(call["data"])
    assert payload == {
        "v": 1,
        "type": "notification",
        "id": 42,
        "ts": 1766234567,
        "kind": "deploy.finished",
        "status": "ok",
        "category": "deploy",
        "channel": "deploys",
        "title": "berserk 0.44.0 desplegado",
        "body": "Imagen …",
        "truncated": False,
        "project": "berserk",
        "host": "k3s-1",
        "tag": "deploy:berserk:0.44.0",
        "url": "https://hub.example/inbox/42",
        "actions": [{"id": "rollback", "label": "Revertir"}],
    }

    # VAPID (RFC 8292): "vapid t=<jwt>, k=<hub public key>", ES256 over the JWT.
    scheme, params = headers["authorization"].split(" ", 1)
    assert scheme == "vapid"
    fields = dict(part.strip().split("=", 1) for part in params.split(","))
    assert fields["k"] == vapid.keys().public_key
    head, claims, signature = fields["t"].split(".")
    claims = json.loads(unb64u(claims))
    assert claims["aud"] == "https://push.example"
    assert claims["sub"] == settings.vapid_subject
    assert claims["exp"] > time.time()
    raw = unb64u(signature)
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64u(fields["k"]))
    public.verify(
        encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:])),
        f"{head}.{fields['t'].split('.')[1]}".encode(),
        ec.ECDSA(hashes.SHA256()),
    )


def test_vapid_key_is_made_once_and_kept_private(client):
    first = vapid.keys()
    assert oct(first.path.stat().st_mode & 0o777) == "0o600"
    vapid._cache.clear()
    assert vapid.keys().public_key == first.public_key
    assert len(unb64u(first.public_key)) == 65  # uncompressed P-256 point
    assert client.get("/api/v1/push/vapid").json() == {"public_key": first.public_key}
