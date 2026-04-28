"""Test fixtures: in-memory env defaults + structlog capture.

Tests run in `APP_ENV=development` with HMAC bypass DISABLED — we set a real
TRIGGER_HMAC_SECRET so the auth tests can sign real payloads. OIDC is left
unset (the admin UI tests can opt into the dev-bypass principal).
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

_TEST_ENV: dict[str, str] = {
    "APP_ENV": "development",
    "LOG_LEVEL": "INFO",
    "SESSION_SECRET_KEY": "x" * 32,
    "DATABASE_URL": "postgresql+psycopg://test:test@localhost:5432/test",
    "REDIS_URL": "redis://localhost:6379/15",
    "ZOOM_S2S_ACCOUNT_ID": "acct",
    "ZOOM_S2S_CLIENT_ID": "cid",
    "ZOOM_S2S_CLIENT_SECRET": "csec",
    "ZOOM_WEBHOOK_SECRET_TOKEN": "z" * 32,
    # Force HMAC ON for tests by setting a non-placeholder value.
    "TRIGGER_HMAC_SECRET": "h" * 32,
    "OUTPUT_DIR": "/tmp/zoom-trim-test-output",
    "SCRATCH_DIR": "/tmp/zoom-trim-test-scratch",
}

for k, v in _TEST_ENV.items():
    os.environ.setdefault(k, v)


@pytest.fixture
def captured_logs(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    yield caplog
