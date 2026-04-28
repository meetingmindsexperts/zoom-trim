"""HMAC verification for headless callers (cron, scheduler).

Replay window: 5 minutes. Constant-time compare. Body is signed verbatim.

Dev-mode bypass: when `settings.dev_auth_bypass` is True (development env
with no HMAC secret configured), the dependency is a no-op so curl-style
testing works without signing.
"""

from __future__ import annotations

import hashlib
import hmac
import time

from fastapi import Header, Request

from app.config import settings
from app.lib.errors import HmacError
from app.logging_config import get_logger

REPLAY_WINDOW_SECONDS = 5 * 60
log = get_logger(__name__)


def _sign(secret: bytes, timestamp: str, body: bytes) -> str:
    msg = timestamp.encode("ascii") + b"." + body
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def verify_trigger_signature(timestamp: str, body: bytes, signature: str) -> None:
    if not timestamp.isdigit():
        raise HmacError("timestamp_format")
    drift = abs(time.time() - int(timestamp))
    if drift > REPLAY_WINDOW_SECONDS:
        raise HmacError(f"timestamp_drift_{int(drift)}s")
    secret = settings.trigger_hmac_secret.get_secret_value().encode("utf-8")
    expected = _sign(secret, timestamp, body)
    if not hmac.compare_digest(expected, signature):
        raise HmacError("signature_mismatch")


async def require_trigger_hmac(
    request: Request,
    x_trigger_timestamp: str | None = Header(default=None),
    x_trigger_signature: str | None = Header(default=None),
) -> None:
    if settings.dev_auth_bypass:
        log.info("auth.trigger.dev_bypass", path=request.url.path)
        return
    if x_trigger_timestamp is None or x_trigger_signature is None:
        raise HmacError("missing_headers")
    body = await request.body()
    verify_trigger_signature(x_trigger_timestamp, body, x_trigger_signature)
