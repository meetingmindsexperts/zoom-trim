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


def _output_filename(job: Job, source: Path) -> str:
    """Stable, collision-resistant name in the output dir.

    Pattern: {YYYY-MM-DD}_{meeting_id}_{recording_uuid_hash}.mp4
    """
    date_part = job.created_at.strftime("%Y-%m-%d")
    safe_uuid = job.recording_uuid.replace("/", "_").replace("=", "")[-12:]
    return f"{date_part}_{job.meeting_id}_{safe_uuid}.mp4"


def finalize(job_id: uuid.UUID) -> None:
    """Move trimmed file out of scratch into the durable output directory."""
    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        scratch = Path(job.scratch_path or "")

    if not scratch.exists() or scratch.stat().st_size == 0:
        raise FinalizeError("source_missing_or_empty")

    os.makedirs(settings.output_dir, exist_ok=True)
    dest = Path(settings.output_dir) / _output_filename(_fresh_job(job_id), scratch)

    # shutil.move is atomic when src/dest are on the same filesystem; otherwise
    # it copies+removes. Either way the dest is fully written before we record
    # the path, so concurrent readers never see a partial file.
    shutil.move(str(scratch), str(dest))

    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        job.scratch_path = None
        job.output_path = str(dest)
        job.output_bytes = dest.stat().st_size

    log.info(
        "finalize.complete",
        job_id=str(job_id),
        output_path=str(dest),
        bytes=dest.stat().st_size,
    )


def _fresh_job(job_id: uuid.UUID) -> Job:
    with session_scope() as s:
        return s.scalars(select(Job).where(Job.id == job_id)).one()
