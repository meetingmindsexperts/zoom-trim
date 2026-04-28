"""Zoom webhook signature verification + URL-validation challenge.

Distinct from the trigger HMAC (`app/auth/api_keys.py`): Zoom uses its own
signature scheme. Both can be active at once — Zoom signs `recording.completed`
events that hit `/webhooks/zoom`, while a scheduler signs `/jobs/fetch` calls
with `TRIGGER_HMAC_SECRET`.

Reference:
  https://developers.zoom.us/docs/api/rest/webhook-reference/

Signature scheme:
  message     = "v0:{x-zm-request-timestamp}:{raw_body_bytes}"
  signature   = "v0=" + hex(HMAC-SHA256(secret_token, message))
  header sent = x-zm-signature
"""

from __future__ import annotations

import hashlib
import hmac
import time

from app.config import settings
from app.lib.errors import HmacError

REPLAY_WINDOW_SECONDS = 5 * 60


def _expected_signature(secret: bytes, timestamp: str, body: bytes) -> str:
    msg = b"v0:" + timestamp.encode("ascii") + b":" + body
    return "v0=" + hmac.new(secret, msg, hashlib.sha256).hexdigest()


def verify_zoom_signature(timestamp: str, body: bytes, signature: str) -> None:
    if settings.zoom_webhook_secret_token is None:
        raise HmacError("zoom_webhook_secret_unset")
    if not timestamp.isdigit():
        raise HmacError("timestamp_format")
    drift = abs(time.time() - int(timestamp))
    if drift > REPLAY_WINDOW_SECONDS:
        raise HmacError(f"timestamp_drift_{int(drift)}s")
    secret = settings.zoom_webhook_secret_token.get_secret_value().encode("utf-8")
    expected = _expected_signature(secret, timestamp, body)
    if not hmac.compare_digest(expected, signature):
        raise HmacError("signature_mismatch")


def url_validation_response(plain_token: str) -> dict[str, str]:
    """Zoom's CRC: respond within 3s with HMAC-SHA256(plain_token, secret) hex."""
    if settings.zoom_webhook_secret_token is None:
        raise HmacError("zoom_webhook_secret_unset")
    secret = settings.zoom_webhook_secret_token.get_secret_value().encode("utf-8")
    encrypted = hmac.new(secret, plain_token.encode("utf-8"), hashlib.sha256).hexdigest()
    return {"plainToken": plain_token, "encryptedToken": encrypted}
