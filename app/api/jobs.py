"""Job endpoints.

POST /jobs/fetch  — trigger a date-range pull from Zoom and enqueue jobs.
GET  /jobs/{id}   — read job status.
GET  /jobs/{id}/download — stream the processed video back to the caller.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.auth.api_keys import require_trigger_hmac
from app.db.session import session_scope
from app.lib.errors import FetchBatchError
from app.logging_config import get_logger
from app.models.job import Job, JobStatus
from app.services.fetch_batch import fetch_and_enqueue

router = APIRouter()
log = get_logger(__name__)


class FetchRequest(BaseModel):
    from_date: date = Field(..., description="Inclusive start date (YYYY-MM-DD)")
    to_date: date = Field(..., description="Inclusive end date (YYYY-MM-DD)")
    user_id: str = Field("me", description="Zoom user id; 'me' uses the S2S app's primary user")


class FetchResponse(BaseModel):
    batch_id: str
    enqueued: int
    skipped_duplicate: int
    skipped_no_video: int


class JobResponse(BaseModel):
    id: uuid.UUID
    recording_uuid: str
    meeting_id: str
    meeting_topic: str | None
    host_email: str | None
    status: JobStatus
    error_code: str | None
    error_detail: str | None
    correlation_id: str
    fetch_batch_id: str | None
    output_path: str | None
    output_bytes: int | None
    original_path: str | None
    original_bytes: int | None
    input_duration_s: float | None
    output_duration_s: float | None
    trim_ratio: float | None
    created_at: datetime
    updated_at: datetime


def _to_response(j: Job) -> JobResponse:
    return JobResponse(
        id=j.id,
        recording_uuid=j.recording_uuid,
        meeting_id=j.meeting_id,
        meeting_topic=j.meeting_topic,
        host_email=j.host_email,
        status=JobStatus(j.status),
        error_code=j.error_code,
        error_detail=j.error_detail,
        correlation_id=j.correlation_id,
        fetch_batch_id=j.fetch_batch_id,
        output_path=j.output_path,
        output_bytes=j.output_bytes,
        original_path=j.original_path,
        original_bytes=j.original_bytes,
        input_duration_s=j.input_duration_s,
        output_duration_s=j.output_duration_s,
        trim_ratio=j.trim_ratio,
        created_at=j.created_at,
        updated_at=j.updated_at,
    )


@router.post("/fetch", response_model=FetchResponse, dependencies=[Depends(require_trigger_hmac)])
def fetch(req: FetchRequest) -> FetchResponse:
    if req.to_date < req.from_date:
        raise FetchBatchError("to_date_before_from_date")
    if (req.to_date - req.from_date).days > 31:
        # Zoom rejects ranges > ~1 month; surface a clear error early.
        raise FetchBatchError("range_too_wide_max_31_days")
    result = fetch_and_enqueue(req.from_date, req.to_date, req.user_id)
    return FetchResponse(
        batch_id=result.batch_id,
        enqueued=result.enqueued,
        skipped_duplicate=result.skipped_duplicate,
        skipped_no_video=result.skipped_no_video,
    )


@router.get("/{job_id}", response_model=JobResponse)
def get_job(job_id: uuid.UUID) -> JobResponse:
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        return _to_response(job)


def _serve_file(path: Path, *, attachment: bool) -> FileResponse:
    headers = None
    if not attachment:
        # Inline playback: tell the browser to render in <video>, not download.
        headers = {"Content-Disposition": f'inline; filename="{path.name}"'}
    return FileResponse(path, media_type="video/mp4", filename=path.name, headers=headers)


def _missing_file_detail(role: str, path: Path) -> dict[str, str]:
    """Helpful error body when a known path no longer resolves on disk.

    The most common cause is a volume-mount mismatch: the worker wrote the
    file to its container's local filesystem, but the API container can't
    see that path. docker-compose.yml needs OUTPUT_DIR mounted on both.
    """
    return {
        "code": f"{role}_missing",
        "expected_at": str(path),
        "hint": (
            "File path is recorded on the job but not visible to the API container. "
            "Most likely OUTPUT_DIR is not a shared volume — see docker-compose.yml. "
            "Ensure both `app` and `worker` mount the same path."
        ),
    }


@router.get("/{job_id}/download")
def download(job_id: uuid.UUID, inline: bool = False) -> FileResponse:
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            log.warning("download.not_found", job_id=str(job_id))
            raise HTTPException(status_code=404, detail="job_not_found")
        if JobStatus(job.status) != JobStatus.SUCCEEDED or not job.output_path:
            log.info("download.not_ready", job_id=str(job_id), status=job.status)
            raise HTTPException(status_code=409, detail="not_ready")
        path = Path(job.output_path)
    if not path.exists():
        log.error(
            "download.output_missing",
            job_id=str(job_id),
            expected_path=str(path),
            hint="OUTPUT_DIR may not be mounted on the API container",
        )
        raise HTTPException(status_code=410, detail=_missing_file_detail("output", path))
    log.info("download.served", job_id=str(job_id), bytes=path.stat().st_size, inline=inline)
    return _serve_file(path, attachment=not inline)


@router.get("/{job_id}/download/original")
def download_original(job_id: uuid.UUID, inline: bool = False) -> FileResponse:
    """Stream the un-trimmed Zoom recording (kept for visual diff / re-trim)."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            log.warning("download.original.not_found", job_id=str(job_id))
            raise HTTPException(status_code=404, detail="job_not_found")
        # Original is available from the moment the download stage finishes,
        # not just after success — useful when trim fails and you want to
        # inspect the raw Zoom file.
        if not job.original_path:
            log.info("download.original.not_available", job_id=str(job_id), status=job.status)
            raise HTTPException(status_code=409, detail="original_not_available")
        path = Path(job.original_path)
    if not path.exists():
        log.error(
            "download.original_missing",
            job_id=str(job_id),
            expected_path=str(path),
            hint="OUTPUT_DIR may not be mounted on the API container",
        )
        raise HTTPException(status_code=410, detail=_missing_file_detail("original", path))
    log.info("download.original.served", job_id=str(job_id), bytes=path.stat().st_size, inline=inline)
    return _serve_file(path, attachment=not inline)
