"""Zoom webhook receiver.

Handles two Zoom event types:
  - endpoint.url_validation     → CRC challenge response (must reply <3s)
  - recording.completed         → enqueue a job for processing

Signature verification is mandatory and runs before any side-effect.
Idempotent: duplicate `recording_uuid` from a Zoom retry is silently ignored
via the UNIQUE constraint on `jobs.recording_uuid`.

The /jobs/fetch endpoint remains in place for backfill and recovery.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, Request
from redis import Redis
from rq import Queue
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.auth import zoom_webhook
from app.config import settings
from app.db.session import session_scope
from app.lib.errors import HmacError
from app.logging_config import get_logger
from app.models.job import Job, JobStatus
from app.utils.correlation import new_correlation_id, set_correlation_id
from app.workers.runner import QUEUE_NAME

router = APIRouter()
log = get_logger(__name__)


@router.post("/zoom")
async def zoom_webhook_endpoint(
    request: Request,
    x_zm_request_timestamp: str | None = Header(default=None),
    x_zm_signature: str | None = Header(default=None),
) -> dict[str, Any]:
    body = await request.body()

    # Parse early so we can return the CRC challenge before signature check —
    # Zoom's url_validation event is unsigned by design.
    payload = _safe_json(body)
    event = payload.get("event")

    if event == "endpoint.url_validation":
        plain_token = (payload.get("payload") or {}).get("plainToken", "")
        log.info("webhook.zoom.url_validation")
        return zoom_webhook.url_validation_response(plain_token)

    # All other events MUST carry a valid signature.
    if x_zm_request_timestamp is None or x_zm_signature is None:
        raise HmacError("missing_zoom_signature_headers")
    zoom_webhook.verify_zoom_signature(x_zm_request_timestamp, body, x_zm_signature)

    if event == "recording.completed":
        return _handle_recording_completed(payload)

    # Acknowledge unhandled events so Zoom doesn't retry forever.
    log.info("webhook.zoom.ignored", event=event)
    return {"status": "ignored"}


# ----------------------------------------------------------------------------
def _safe_json(body: bytes) -> dict[str, Any]:
    import json

    try:
        parsed = json.loads(body or b"{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _handle_recording_completed(payload: dict[str, Any]) -> dict[str, Any]:
    """Insert a job per recording_file in the meeting; enqueue each."""
    obj = payload.get("payload", {}).get("object", {}) or {}
    meeting_id = str(obj.get("id", ""))
    meeting_uuid = obj.get("uuid")
    topic = obj.get("topic")
    host_email = obj.get("host_email")
    start_time = obj.get("start_time")
    duration = obj.get("duration")
    recording_files = obj.get("recording_files") or []

    if not meeting_id or not recording_files:
        log.info("webhook.zoom.empty_recording", meeting_id=meeting_id)
        return {"status": "skipped_empty"}

    # Pick the preferred file type per the configured order — same logic as
    # the date-range fetch path.
    chosen = _select_preferred(recording_files)
    if chosen is None:
        log.info("webhook.zoom.no_preferred_type", meeting_id=meeting_id)
        return {"status": "no_preferred_type"}

    cid = new_correlation_id()
    set_correlation_id(cid)

    try:
        job_id = _create_job(
            meeting_id=meeting_id,
            meeting_uuid=meeting_uuid,
            topic=topic,
            host_email=host_email,
            start_time=start_time,
            duration=duration,
            recording_file=chosen,
            correlation_id=cid,
        )
    except IntegrityError:
        log.info("webhook.zoom.duplicate", recording_uuid=chosen.get("id"))
        return {"status": "duplicate"}

    conn = Redis.from_url(settings.redis_url.get_secret_value())
    queue = Queue(QUEUE_NAME, connection=conn)
    queue.enqueue("app.workers.pipeline.run_pipeline", str(job_id), job_timeout=7200)

    log.info(
        "webhook.zoom.enqueued",
        job_id=str(job_id),
        recording_uuid=chosen.get("id"),
        meeting_id=meeting_id,
    )
    return {"status": "enqueued", "job_id": str(job_id)}


def _select_preferred(files: list[dict[str, Any]]) -> dict[str, Any] | None:
    by_type: dict[str, dict[str, Any]] = {}
    for f in files:
        if f.get("file_extension", "").upper() != "MP4":
            continue
        if f.get("status") not in (None, "completed"):
            # `recording.completed` events sometimes carry status=completed,
            # sometimes omit it. Accept either; reject explicit non-completed.
            continue
        rtype = f.get("recording_type") or ""
        by_type.setdefault(rtype, f)
    for preferred in settings.zoom_preferred_file_types:
        if preferred in by_type:
            return by_type[preferred]
    return None


def _create_job(
    *,
    meeting_id: str,
    meeting_uuid: str | None,
    topic: str | None,
    host_email: str | None,
    start_time: str | None,
    duration: int | None,
    recording_file: dict[str, Any],
    correlation_id: str,
) -> Any:
    with session_scope() as s:
        existing = s.scalar(select(Job).where(Job.recording_uuid == recording_file["id"]))
        if existing is not None:
            raise IntegrityError("duplicate", None, None)  # type: ignore[arg-type]
        job = Job(
            recording_uuid=recording_file["id"],
            meeting_id=meeting_id,
            meeting_topic=topic,
            host_email=host_email,
            source_event={
                "meeting_uuid": meeting_uuid,
                "start_time": start_time,
                "duration": duration,
                "recording_file": {
                    k: v for k, v in recording_file.items() if k != "download_token"
                },
            },
            scratch_path=None,
            status=JobStatus.PENDING.value,
            correlation_id=correlation_id,
            fetch_batch_id=None,  # webhook-originated, not part of a batch
        )
        s.add(job)
        s.flush()
        return job.id
