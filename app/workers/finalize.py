"""Stage 3: move trimmed file from scratch -> output dir; record output_path.

Replaces the old SharePoint upload step. The processed video is the final
deliverable; the admin UI exposes a download endpoint for it.
"""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.db.session import session_scope
from app.lib.errors import FinalizeError
from app.logging_config import get_logger
from app.models.job import Job

log = get_logger(__name__)


def _output_basename(job: Job) -> str:
    """Stable, collision-resistant base name (no extension) in the output dir.

    Pattern: {YYYY-MM-DD}_{meeting_id}_{recording_uuid_hash}
    """
    date_part = job.created_at.strftime("%Y-%m-%d")
    safe_uuid = job.recording_uuid.replace("/", "_").replace("=", "")[-12:]
    return f"{date_part}_{job.meeting_id}_{safe_uuid}"


def finalize(job_id: uuid.UUID) -> None:
    """Move trimmed + original out of scratch into the durable output directory.

    The trimmed file is the deliverable; the original is kept alongside so the
    admin UI can serve both for visual diffing / re-trim with custom params.
    """
    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        trimmed_scratch = Path(job.scratch_path or "")
        original_scratch = Path(job.original_path or "")

    if not trimmed_scratch.exists() or trimmed_scratch.stat().st_size == 0:
        raise FinalizeError("source_missing_or_empty")

    os.makedirs(settings.output_dir, exist_ok=True)
    base = _output_basename(_fresh_job(job_id))
    trimmed_dest = Path(settings.output_dir) / f"{base}.trimmed.mp4"
    original_dest = Path(settings.output_dir) / f"{base}.original.mp4"

    # shutil.move is atomic when src/dest are on the same filesystem; otherwise
    # it copies+removes. Either way the dest is fully written before we record
    # the path, so concurrent readers never see a partial file.
    shutil.move(str(trimmed_scratch), str(trimmed_dest))

    original_bytes: int | None = None
    if original_scratch.exists() and original_scratch != trimmed_scratch:
        shutil.move(str(original_scratch), str(original_dest))
        original_bytes = original_dest.stat().st_size
    else:
        # If something cleaned the original out from under us, drop the
        # reference rather than fail the whole job — the trimmed deliverable
        # still landed.
        original_dest = None  # type: ignore[assignment]

    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        job.scratch_path = None
        job.output_path = str(trimmed_dest)
        job.output_bytes = trimmed_dest.stat().st_size
        if original_dest is not None:
            job.original_path = str(original_dest)
            job.original_bytes = original_bytes
        else:
            job.original_path = None
            job.original_bytes = None

    log.info(
        "finalize.complete",
        job_id=str(job_id),
        output_path=str(trimmed_dest),
        bytes=trimmed_dest.stat().st_size,
        original_kept=original_dest is not None,
    )


def _fresh_job(job_id: uuid.UUID) -> Job:
    with session_scope() as s:
        return s.scalars(select(Job).where(Job.id == job_id)).one()
