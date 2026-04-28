"""End-to-end pipeline: download -> trim -> finalize.

The deliverable is the processed video on local disk. No SharePoint upload.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.db.session import session_scope
from app.lib.errors import PipelineError
from app.logging_config import get_logger
from app.models.job import VALID_TRANSITIONS, Job, JobStatus
from app.utils.correlation import set_correlation_id
from app.workers.download import download_recording
from app.workers.finalize import finalize
from app.workers.trim import trim_recording

log = get_logger(__name__)


def _transition(job: Job, new: JobStatus) -> None:
    current = JobStatus(job.status)
    if new not in VALID_TRANSITIONS[current]:
        raise PipelineError(f"invalid_transition {current.value} -> {new.value}")
    job.status = new.value


def _heartbeat(job: Job) -> None:
    job.last_heartbeat = datetime.now(timezone.utc)


def run_pipeline(job_id: str) -> None:
    """Idempotent: every external call checks state before acting."""
    job_uuid = uuid.UUID(job_id)
    with session_scope() as s:
        job = s.scalar(select(Job).where(Job.id == job_uuid))
        if job is None:
            log.error("pipeline.job_missing", job_id=job_id)
            return
        set_correlation_id(job.correlation_id)
        if JobStatus(job.status) != JobStatus.PENDING:
            log.info("pipeline.skip_non_pending", job_id=job_id, status=job.status)
            return
        _transition(job, JobStatus.DOWNLOADING)
        _heartbeat(job)

    try:
        download_recording(job_uuid)
        with session_scope() as s:
            job = s.scalars(select(Job).where(Job.id == job_uuid)).one()
            _transition(job, JobStatus.TRIMMING)
            _heartbeat(job)

        trim_recording(job_uuid)
        with session_scope() as s:
            job = s.scalars(select(Job).where(Job.id == job_uuid)).one()
            _transition(job, JobStatus.FINALIZING)
            _heartbeat(job)

        finalize(job_uuid)
        with session_scope() as s:
            job = s.scalars(select(Job).where(Job.id == job_uuid)).one()
            _transition(job, JobStatus.SUCCEEDED)
            _heartbeat(job)

        log.info("pipeline.complete", job_id=job_id)

    except PipelineError as e:
        with session_scope() as s:
            job = s.scalars(select(Job).where(Job.id == job_uuid)).one()
            job.status = JobStatus.FAILED.value
            job.error_code = e.code
            job.error_detail = str(e)
        log.error("pipeline.failed", job_id=job_id, code=e.code)
        raise
