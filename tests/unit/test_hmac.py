"""HMAC verification — replay window and timing-safe compare."""

from __future__ import annotations

import hashlib
import hmac
import time

import pytest

from app.auth.api_keys import REPLAY_WINDOW_SECONDS, verify_trigger_signature
from app.config import settings
from app.lib.errors import HmacError


def _sign(ts: str, body: bytes) -> str:
    secret = settings.trigger_hmac_secret.get_secret_value().encode("utf-8")
    return hmac.new(secret, ts.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()


def test_valid_signature_passes() -> None:
    ts = str(int(time.time()))
    body = b'{"hello":"world"}'
    sig = _sign(ts, body)
    verify_trigger_signature(ts, body, sig)


def test_stale_timestamp_rejected() -> None:
    stale = str(int(time.time()) - REPLAY_WINDOW_SECONDS - 5)
    body = b"{}"
    sig = _sign(stale, body)
    with pytest.raises(HmacError):
        verify_trigger_signature(stale, body, sig)


def test_tampered_body_rejected() -> None:
    ts = str(int(time.time()))
    sig = _sign(ts, b"original")
    with pytest.raises(HmacError):
        verify_trigger_signature(ts, b"tampered", sig)


def test_non_numeric_timestamp_rejected() -> None:
    with pytest.raises(HmacError):
        verify_trigger_signature("not-a-ts", b"{}", "deadbeef")
