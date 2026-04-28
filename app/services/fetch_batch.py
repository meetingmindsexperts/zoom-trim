"""Pull recordings for a date range and enqueue a job per recording.

Replaces the old webhook-driven flow. Idempotent: a UNIQUE constraint on
`recording_uuid` means re-running the same range only enqueues new ones.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from redis import Redis
from rq import Queue
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db.session import session_scope
from app.integrations import zoom
from app.logging_config import get_logger
from app.models.job import Job, JobStatus
from app.utils.correlation import new_correlation_id
from app.workers.runner import QUEUE_NAME

log = get_logger(__name__)


@dataclass
class FetchResult:
    batch_id: str
    enqueued: int
    skipped_duplicate: int
    skipped_no_video: int


def fetch_and_enqueue(
    from_date: date,
    to_date: date,
    user_id: str = "me",
) -> FetchResult:
    batch_id = new_correlation_id()
    enqueued = 0
    skipped_dup = 0
    skipped_novideo = 0

    conn = Redis.from_url(settings.redis_url.get_secret_value())
    queue = Queue(QUEUE_NAME, connection=conn)

    for rec in zoom.list_recordings(from_date=from_date, to_date=to_date, user_id=user_id):
        recording_file = rec["recording_file"]
        if not recording_file.get("download_url"):
            skipped_novideo += 1
            continue

        try:
            job_id = _create_job(rec, batch_id)
        except IntegrityError:
            skipped_dup += 1
            continue

        queue.enqueue("app.workers.pipeline.run_pipeline", str(job_id), job_timeout=7200)
        enqueued += 1

    log.info(
        "fetch_batch.complete",
        batch_id=batch_id,
        enqueued=enqueued,
        skipped_duplicate=skipped_dup,
        skipped_no_video=skipped_novideo,
        from_date=from_date.isoformat(),
        to_date=to_date.isoformat(),
    )
    return FetchResult(
        batch_id=batch_id,
        enqueued=enqueued,
        skipped_duplicate=skipped_dup,
        skipped_no_video=skipped_novideo,
    )


def _create_job(rec: dict[str, Any], batch_id: str) -> uuid.UUID:
    rec_file = rec["recording_file"]
    cid = new_correlation_id()
    with session_scope() as s:
        existing = s.scalar(select(Job).where(Job.recording_uuid == rec_file["id"]))
        if existing is not None:
            raise IntegrityError("duplicate", None, None)  # type: ignore[arg-type]
        job = Job(
            recording_uuid=rec_file["id"],
            meeting_id=str(rec["meeting_id"]),
            meeting_topic=rec.get("topic"),
            host_email=rec.get("host_email"),
            source_event={
                "meeting_uuid": rec.get("meeting_uuid"),
                "start_time": rec.get("start_time"),
                "duration": rec.get("duration"),
                "recording_file": {
                    k: v
                    for k, v in rec_file.items()
                    # download_token is short-lived; we re-resolve at download time.
                    if k != "download_token"
                },
            },
            scratch_path=None,
            status=JobStatus.PENDING.value,
            correlation_id=cid,
            fetch_batch_id=batch_id,
        )
        s.add(job)
        s.flush()
        return job.id
