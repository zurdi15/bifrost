import hashlib
import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from tests.authutil import oidc, operator  # noqa: F401 — fixtures every module can ask for

ENROLL_TOKEN = "test-enroll-token"
FINGERPRINT = hashlib.sha256(b"machine-id-test").hexdigest()


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "enroll_token", ENROLL_TOKEN)
    monkeypatch.setattr(settings, "auto_approve", True)
    # Fast writer cadence so tests can wait milliseconds, not seconds. The
    # row threshold of 1 is what actually makes flushes deterministic: every
    # sample flushes on the same wakeup that received it, so starved CI
    # runners can't stall the timer past a test's polling deadline.
    monkeypatch.setattr("app.metrics.store.FLUSH_INTERVAL_S", 0.05)
    monkeypatch.setattr("app.metrics.store.FLUSH_MAX_ROWS", 1)

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def quiet_delivery(client: TestClient) -> None:
    """For tests that drive a DeliveryWorker by hand: stop the app's own.

    The app's worker polls for due deliveries in the background; left
    running, it claims a seeded delivery before the test's worker does, so
    the test's run_once finds nothing to send (or an attempt too many)."""
    client.portal.call(client.app.state.delivery.stop)


def hello_frame(hostname: str = "testnode", proto: int = 1) -> str:
    return json.dumps(
        {
            "t": "hello",
            "proto": proto,
            "agent_version": "0.1.0-test",
            "hostname": hostname,
            "os": "linux",
            "arch": "amd64",
            "boot_ts": 1000,
            "caps": ["system"],
        }
    )


def metrics_frame(seq: int, ts: int, samples: dict[str, float]) -> str:
    return json.dumps(
        {
            "t": "metrics",
            "seq": seq,
            "ts": ts,
            "samples": [{"name": k, "value": v} for k, v in samples.items()],
        }
    )


def agent_headers(token: str = ENROLL_TOKEN, fingerprint: str = FINGERPRINT) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Bifrost-Fingerprint": fingerprint,
    }
