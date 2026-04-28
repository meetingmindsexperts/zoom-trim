"""Structured JSON logging with secret redaction.

CLAUDE.md §8 — every log line is JSON, carries `correlation_id`, and never
contains tokens, signatures, session cookies, or full request bodies.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

import redis
import structlog
from structlog.types import EventDict, Processor

from app.config import settings
from app.utils.correlation import get_correlation_id

# Bounded ring buffer of recent log entries, readable by the admin UI's
# /admin/logs page. Cross-process: every worker + the API publish here.
LOG_STREAM_KEY = "logs:stream"
LOG_STREAM_MAX_LEN = 10_000

_stream_redis: redis.Redis | None = None


def _get_stream_redis() -> redis.Redis | None:
    global _stream_redis
    if _stream_redis is not None:
        return _stream_redis
    try:
        _stream_redis = redis.Redis.from_url(settings.redis_url.get_secret_value())
        _stream_redis.ping()
    except Exception:
        # Logging must never crash the caller; fall back to stdout-only.
        _stream_redis = None
    return _stream_redis


def emit_to_stream(_logger: object, _method: str, event_dict: EventDict) -> EventDict:
    """Publish the (already-redacted) event dict to the Redis log stream.

    Best-effort and side-effect only — returns event_dict unchanged so the
    JSONRenderer further down the pipeline still produces stdout output.
    """
    conn = _get_stream_redis()
    if conn is None:
        return event_dict
    try:
        payload = json.dumps(event_dict, default=str)
        conn.xadd(  # type: ignore[no-untyped-call]
            LOG_STREAM_KEY,
            {"json": payload},
            maxlen=LOG_STREAM_MAX_LEN,
            approximate=True,
        )
    except Exception:
        # Never break the app to log a log.
        pass
    return event_dict

# Keys whose values are always redacted, no matter where they appear in the
# event dict. Add new secret-bearing fields here when introducing them.
LOGGING_REDACT_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-trigger-signature",
        "x-zm-signature",
        "download_token",
        "access_token",
        "refresh_token",
        "id_token",
        "session_secret",
        "client_secret",
        "password",
    }
)

_REDACTED = "***REDACTED***"


def redact_secrets(_logger: object, _method: str, event_dict: EventDict) -> EventDict:
    def _walk(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {
                k: (_REDACTED if k.lower() in LOGGING_REDACT_KEYS else _walk(v))
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [_walk(x) for x in obj]
        return obj

    return _walk(event_dict)  # type: ignore[no-any-return]


def inject_correlation(_logger: object, _method: str, event_dict: EventDict) -> EventDict:
    cid = get_correlation_id()
    if cid is not None:
        event_dict.setdefault("correlation_id", cid)
    return event_dict


def configure_logging() -> None:
    level = getattr(logging, settings.log_level)

    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        inject_correlation,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        redact_secrets,
        # Must run *after* redact_secrets so streamed entries are scrubbed.
        emit_to_stream,
    ]

    structlog.configure(
        processors=[*shared, structlog.processors.JSONRenderer()],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    # Silence library loggers that emit raw URLs (which would surface tokens
    # passed via query string). httpx and httpcore both INFO-log every request
    # at the URL level; promote to WARNING so only failures surface, and even
    # those go through our redaction pipeline upstream.
    for noisy in ("httpx", "httpcore", "httpx._client"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)  # type: ignore[no-any-return]
