"""Zoom Server-to-Server OAuth client + recordings listing.

Replaces webhook-driven flow: callers ask for a date range and we page through
Zoom's recordings endpoint. Tokens cached in Redis (TTL = expiry - 60s).
"""

from __future__ import annotations

import time
import urllib.parse
from base64 import b64encode
from collections.abc import Iterator
from datetime import date
from typing import Any

import httpx
import redis

from app.config import settings
from app.lib.errors import DownloadTokenExpiredError, SourceGoneError, ZoomAPIError
from app.logging_config import get_logger

log = get_logger(__name__)

ZOOM_OAUTH_URL = "https://zoom.us/oauth/token"
ZOOM_API_BASE = "https://api.zoom.us/v2"
TOKEN_CACHE_KEY = "zoom:s2s:access_token"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
PAGE_SIZE = 300  # Zoom max

_redis = redis.Redis.from_url(settings.redis_url.get_secret_value())


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
def _basic_auth() -> str:
    raw = (
        f"{settings.zoom_s2s_client_id.get_secret_value()}:"
        f"{settings.zoom_s2s_client_secret.get_secret_value()}"
    ).encode("utf-8")
    return "Basic " + b64encode(raw).decode("ascii")


def get_access_token() -> str:
    cached = _redis.get(TOKEN_CACHE_KEY)
    if cached:
        return cached.decode("ascii") if isinstance(cached, bytes) else str(cached)
    started = time.monotonic()
    with httpx.Client(timeout=TIMEOUT) as client:
        resp = client.post(
            ZOOM_OAUTH_URL,
            params={
                "grant_type": "account_credentials",
                "account_id": settings.zoom_s2s_account_id.get_secret_value(),
            },
            headers={"Authorization": _basic_auth()},
        )
    log.info(
        "zoom.oauth.refresh",
        status=resp.status_code,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    resp.raise_for_status()
    data = resp.json()
    token = str(data["access_token"])
    ttl = max(int(data.get("expires_in", 3600)) - 60, 60)
    _redis.set(TOKEN_CACHE_KEY, token, ex=ttl)
    return token


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {get_access_token()}"}


# ---------------------------------------------------------------------------
# Listing recordings by date range
# ---------------------------------------------------------------------------
def list_recordings(
    from_date: date,
    to_date: date,
    user_id: str = "me",
) -> Iterator[dict[str, Any]]:
    """Yield each recording_file dict in the [from_date, to_date] range.

    Zoom paginates by `next_page_token`. Date range cannot exceed 1 month per
    Zoom; callers wanting more should chunk and call repeatedly.
    """
    page_token: str | None = None
    total_meetings = 0
    total_files = 0
    started = time.monotonic()

    while True:
        params: dict[str, Any] = {
            "from": from_date.isoformat(),
            "to": to_date.isoformat(),
            "page_size": PAGE_SIZE,
        }
        if page_token:
            params["next_page_token"] = page_token

        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.get(
                f"{ZOOM_API_BASE}/users/{user_id}/recordings",
                headers=_auth_headers(),
                params=params,
            )
        if resp.status_code == 401:
            raise DownloadTokenExpiredError("zoom_oauth_rejected")
        if resp.status_code >= 400:
            raise ZoomAPIError(f"list_{resp.status_code}: {resp.text[:200]}")

        body = resp.json()
        meetings = body.get("meetings", [])
        total_meetings += len(meetings)

        for meeting in meetings:
            for rec_file in _select_preferred_files(meeting):
                total_files += 1
                yield {
                    "meeting_uuid": meeting.get("uuid"),
                    "meeting_id": str(meeting.get("id")),
                    "topic": meeting.get("topic"),
                    "host_email": meeting.get("host_email"),
                    "start_time": meeting.get("start_time"),
                    "duration": meeting.get("duration"),
                    "recording_file": rec_file,
                }

        page_token = body.get("next_page_token") or None
        if not page_token:
            break

    log.info(
        "zoom.list_recordings.done",
        from_date=from_date.isoformat(),
        to_date=to_date.isoformat(),
        meetings=total_meetings,
        files=total_files,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _select_preferred_files(meeting: dict[str, Any]) -> list[dict[str, Any]]:
    """Pick the single best file per meeting per the configured preference order.

    A meeting carries multiple `recording_files` (gallery view, speaker view,
    audio-only, chat, transcript). We want exactly one video file per meeting.
    """
    files = meeting.get("recording_files") or []
    by_type: dict[str, dict[str, Any]] = {}
    for f in files:
        rtype = f.get("recording_type") or ""
        # Skip non-video assets outright.
        if f.get("file_extension", "").upper() != "MP4":
            continue
        if f.get("status") != "completed":
            continue
        by_type.setdefault(rtype, f)

    for preferred in settings.zoom_preferred_file_types:
        if preferred in by_type:
            return [by_type[preferred]]
    return []


# ---------------------------------------------------------------------------
# Per-recording fresh download URL (token rotates every ~24h)
# ---------------------------------------------------------------------------
def _encode_meeting_path(meeting_identifier: str) -> str:
    # Numeric meeting IDs return only the live/most-recent instance and 400
    # for older recordings. Past meetings must be addressed by their UUID,
    # which Zoom requires double-URL-encoded when it begins with `/` or
    # contains `//` (see Zoom API docs and CLAUDE.md §17).
    once = urllib.parse.quote(meeting_identifier, safe="")
    needs_double = meeting_identifier.startswith("/") or "//" in meeting_identifier
    return urllib.parse.quote(once, safe="") if needs_double else once


def fetch_fresh_download_url(meeting_uuid: str, recording_id: str) -> str:
    encoded = _encode_meeting_path(meeting_uuid)
    url = f"{ZOOM_API_BASE}/meetings/{encoded}/recordings"
    started = time.monotonic()
    with httpx.Client(timeout=TIMEOUT) as client:
        resp = client.get(url, headers=_auth_headers())
    log.info(
        "zoom.recording.fetch",
        meeting_uuid=meeting_uuid,
        status=resp.status_code,
        duration_ms=int((time.monotonic() - started) * 1000),
        body_preview=resp.text[:200] if resp.status_code >= 400 else None,
    )
    if resp.status_code == 404:
        raise SourceGoneError(meeting_uuid)
    if resp.status_code == 401:
        raise DownloadTokenExpiredError("zoom_oauth_rejected")
    resp.raise_for_status()
    files = resp.json().get("recording_files", [])
    for f in files:
        if f.get("id") == recording_id and f.get("download_url"):
            return str(f["download_url"])
    raise SourceGoneError(f"recording {recording_id} not in meeting {meeting_uuid}")
