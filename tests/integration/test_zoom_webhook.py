"""POST /webhooks/zoom — URL-validation challenge + signature verification.

Doesn't exercise enqueue (which would need real Postgres + Redis); the unit
tests for `zoom_webhook` cover signature math, and `test_fetch_endpoint`
covers the enqueue path.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

# Set the secret BEFORE importing the app so config.py picks it up.
os.environ.setdefault("ZOOM_WEBHOOK_SECRET_TOKEN", "z" * 32)

from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _zoom_sign(body: bytes) -> tuple[str, str]:
    ts = str(int(time.time()))
    assert settings.zoom_webhook_secret_token is not None
    secret = settings.zoom_webhook_secret_token.get_secret_value().encode("utf-8")
    msg = b"v0:" + ts.encode("ascii") + b":" + body
    sig = "v0=" + hmac.new(secret, msg, hashlib.sha256).hexdigest()
    return ts, sig


def test_url_validation_challenge(client: TestClient) -> None:
    body = {
        "event": "endpoint.url_validation",
        "payload": {"plainToken": "qgg8vlvZRS6UYooatFL8Aw"},
    }
    resp = client.post("/webhooks/zoom", json=body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["plainToken"] == "qgg8vlvZRS6UYooatFL8Aw"
    # Validate the encrypted token math ourselves.
    assert settings.zoom_webhook_secret_token is not None
    secret = settings.zoom_webhook_secret_token.get_secret_value().encode("utf-8")
    expected = hmac.new(secret, b"qgg8vlvZRS6UYooatFL8Aw", hashlib.sha256).hexdigest()
    assert data["encryptedToken"] == expected


def test_unsigned_event_rejected(client: TestClient) -> None:
    body = json.dumps({"event": "recording.completed", "payload": {}}).encode()
    resp = client.post(
        "/webhooks/zoom",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 401


def test_invalid_signature_rejected(client: TestClient) -> None:
    body = json.dumps({"event": "recording.completed", "payload": {}}).encode()
    resp = client.post(
        "/webhooks/zoom",
        content=body,
        headers={
            "x-zm-request-timestamp": str(int(time.time())),
            "x-zm-signature": "v0=deadbeef",
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 401


def test_signed_unhandled_event_acknowledged(client: TestClient) -> None:
    body = json.dumps({"event": "meeting.started", "payload": {}}).encode()
    ts, sig = _zoom_sign(body)
    resp = client.post(
        "/webhooks/zoom",
        content=body,
        headers={
            "x-zm-request-timestamp": ts,
            "x-zm-signature": sig,
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {"status": "ignored"}
