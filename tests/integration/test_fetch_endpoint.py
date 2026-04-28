"""POST /jobs/fetch — auth + validation paths.

The `fetch_and_enqueue` service is monkey-patched; this test only exercises
the HTTP layer (HMAC, range validation, response shape).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import fetch_batch


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _sign(body: bytes) -> tuple[str, str]:
    ts = str(int(time.time()))
    secret = settings.trigger_hmac_secret.get_secret_value().encode("utf-8")
    return ts, hmac.new(secret, ts.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()


def _stub_fetch_result(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(from_date, to_date, user_id="me"):  # type: ignore[no-untyped-def]
        return fetch_batch.FetchResult(
            batch_id="01HW000000000000000000",
            enqueued=2,
            skipped_duplicate=1,
            skipped_no_video=0,
        )

    monkeypatch.setattr(fetch_batch, "fetch_and_enqueue", fake)
    # Re-import the route's reference too:
    from app.api import jobs as jobs_api

    monkeypatch.setattr(jobs_api, "fetch_and_enqueue", fake)


def test_unsigned_rejected(client: TestClient) -> None:
    """In tests we configure a real HMAC secret, so unsigned calls are 401."""
    resp = client.post("/jobs/fetch", json={"from_date": "2026-04-01", "to_date": "2026-04-02"})
    assert resp.status_code == 401  # missing trigger headers => HmacError


def test_invalid_signature_rejected(client: TestClient) -> None:
    body = json.dumps({"from_date": "2026-04-01", "to_date": "2026-04-02"}).encode()
    resp = client.post(
        "/jobs/fetch",
        content=body,
        headers={
            "x-trigger-timestamp": str(int(time.time())),
            "x-trigger-signature": "deadbeef",
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 401


def test_range_too_wide(client: TestClient) -> None:
    body = json.dumps({"from_date": "2026-01-01", "to_date": "2026-03-01"}).encode()
    ts, sig = _sign(body)
    resp = client.post(
        "/jobs/fetch",
        content=body,
        headers={
            "x-trigger-timestamp": ts,
            "x-trigger-signature": sig,
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "range_too_wide_max_31_days"


def test_happy_path(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    _stub_fetch_result(monkeypatch)
    body = json.dumps({"from_date": "2026-04-01", "to_date": "2026-04-02"}).encode()
    ts, sig = _sign(body)
    resp = client.post(
        "/jobs/fetch",
        content=body,
        headers={
            "x-trigger-timestamp": ts,
            "x-trigger-signature": sig,
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["enqueued"] == 2
    assert payload["skipped_duplicate"] == 1
    assert payload["batch_id"]
