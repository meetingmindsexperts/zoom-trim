"""Stage 1: download recording from Zoom into scratch volume.

Resumable with `Range`. 5 retries with exponential backoff. Pre-flight disk
check at 4× expected size. CLAUDE.md §9.2.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx
from sqlalchemy import select
from tenacity import retry, stop_after_attempt, wait_exponential

from app.config import settings
from app.db.session import session_scope
from app.integrations import zoom
from app.lib.errors import (
    CorruptSourceError,
    DownloadTokenExpiredError,
    OversizedRecordingError,
    SourceGoneError,
    UnreadableSourceError,
)
from app.logging_config import get_logger
from app.models.job import Job
from app.utils.disk import assert_free_for

log = get_logger(__name__)

CHUNK_BYTES = 8 * 1024 * 1024  # 8 MB
MIN_FILE_BYTES = 1 * 1024 * 1024  # §9.2: anything <1MB is treated as corrupt
DOWNLOAD_TIMEOUT = httpx.Timeout(connect=15.0, read=120.0, write=60.0, pool=15.0)


def _scratch_path(job: Job) -> Path:
    safe_name = f"{job.meeting_id}_{job.recording_uuid}.mp4"
    safe_name = safe_name.replace("/", "_").replace("..", "_")
    return Path(settings.scratch_dir) / safe_name


def _scrub_url(url: str) -> str:
    # Strip query string + path-embedded play/download token so OAuth tokens
    # and per-recording signatures never reach logs or exceptions.
    host_path, _, _ = url.partition("?")
    parts = host_path.split("/")
    return "/".join(parts[:5]) + ("/<token>" if len(parts) > 5 else "")


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=1, max=16))
def _download_with_resume(url: str, dest: Path, expected_size: int | None) -> int:
    headers = {}
    start = dest.stat().st_size if dest.exists() else 0
    # Short-circuit when scratch already holds a complete file (e.g. from a
    # previous worker run that died after finishing the bytes but before
    # writing scratch_path to the DB). Without this, asking for
    # `Range: bytes=<total>-` triggers 416 from Zoom's CDN.
    if expected_size and start >= expected_size:
        log.info("download.already_complete", path=str(dest), bytes=start)
        return start
    if start:
        headers["Range"] = f"bytes={start}-"
    try:
        with httpx.Client(timeout=DOWNLOAD_TIMEOUT, follow_redirects=True) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 401:
                    raise DownloadTokenExpiredError("zoom_download_401")
                if resp.status_code == 404:
                    raise SourceGoneError(_scrub_url(url))
                resp.raise_for_status()
                mode = "ab" if start else "wb"
                with dest.open(mode) as f:
                    for chunk in resp.iter_bytes(CHUNK_BYTES):
                        f.write(chunk)
    except httpx.HTTPStatusError as e:
        # Re-raise with a scrubbed message — the default str(e) includes the
        # full URL with AWS-signed query params, which ends up in tracebacks
        # printed by RQ to stdout. Never let those reach logs.
        raise httpx.HTTPStatusError(  # noqa: B904
            f"{e.response.status_code} for {_scrub_url(str(e.request.url))}",
            request=e.request,
            response=e.response,
        ) from None
    final = dest.stat().st_size
    if expected_size and final != expected_size:
        raise CorruptSourceError(f"expected {expected_size} got {final}")
    return final


def download_recording(job_id: uuid.UUID) -> None:
    with session_scope() as s:
        job = s.scalar(select(Job).where(Job.id == job_id))
        assert job is not None
        recording_uuid = job.recording_uuid
        recording_file = job.source_event.get("recording_file") or {}
        recording_id = recording_file.get("id") or recording_uuid
        # Past-meeting recordings must be addressed by meeting UUID, not the
        # numeric meeting ID — the latter only resolves the live instance.
        meeting_uuid = job.source_event.get("meeting_uuid") or job.meeting_id
        captured_download_url = recording_file.get("download_url")
        expected_size = recording_file.get("file_size")
        dest = _scratch_path(job)

    if expected_size and expected_size > settings.max_recording_bytes:
        raise OversizedRecordingError(f"size={expected_size}")
    assert_free_for(int(expected_size or settings.max_recording_bytes))

    os.makedirs(settings.scratch_dir, exist_ok=True)

    # Prefer the URL captured at list-time (works for ~24h with a fresh OAuth
    # bearer). Only fall back to /meetings/{uuid}/recordings if it's missing
    # or the token is rejected.
    def _build_auth_url(base: str) -> str:
        return f"{base}?access_token={zoom.get_access_token()}"

    base_url = captured_download_url or zoom.fetch_fresh_download_url(meeting_uuid, recording_id)

    try:
        size = _download_with_resume(_build_auth_url(base_url), dest, expected_size)
    except DownloadTokenExpiredError:
        # Captured URL no longer accepts the token; resolve a fresh one.
        refreshed = zoom.fetch_fresh_download_url(meeting_uuid, recording_id)
        size = _download_with_resume(_build_auth_url(refreshed), dest, expected_size)

    if size < MIN_FILE_BYTES:
        raise CorruptSourceError(f"size={size}")

    if not _is_readable_media(dest):
        raise UnreadableSourceError(str(dest))

    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        job.scratch_path = str(dest)
        # Track the un-trimmed source so the admin UI can serve it for review.
        # finalize() will rewrite this to the post-move path inside OUTPUT_DIR.
        job.original_path = str(dest)
        job.original_bytes = size

    log.info(
        "download.complete",
        job_id=str(job_id),
        recording_uuid=recording_uuid,
        bytes=size,
    )


def _is_readable_media(path: Path) -> bool:
    """Probe via ffprobe; quick sanity check before passing to auto-editor."""
    import shutil
    import subprocess

    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        # If ffprobe missing in dev image, skip — assume readable.
        return True
    try:
        rc = subprocess.run(  # noqa: S603 — fixed args, no shell
            [ffprobe, "-v", "error", "-show_streams", str(path)],
            capture_output=True,
            timeout=30,
            check=False,
        )
        return rc.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False
