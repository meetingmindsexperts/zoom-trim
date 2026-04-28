"""Asserts that redaction never emits known-secret values. CLAUDE.md §8.5."""

from __future__ import annotations

from app.logging_config import redact_secrets


def test_redacts_authorization() -> None:
    out = redact_secrets(None, "info", {"Authorization": "Bearer s3cr3t"})
    assert out["Authorization"] == "***REDACTED***"


def test_redacts_nested_download_token() -> None:
    out = redact_secrets(None, "info", {"event": {"download_token": "abc"}})
    assert out["event"]["download_token"] == "***REDACTED***"


def test_redacts_trigger_signature() -> None:
    out = redact_secrets(None, "info", {"x-trigger-signature": "abc"})
    assert out["x-trigger-signature"] == "***REDACTED***"


def test_keeps_innocent_keys() -> None:
    out = redact_secrets(None, "info", {"job_id": "abc", "duration_ms": 42})
    assert out == {"job_id": "abc", "duration_ms": 42}
