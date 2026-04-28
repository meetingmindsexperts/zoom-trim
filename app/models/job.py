"""Job model + state machine constants."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Integer,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class JobStatus(StrEnum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    TRIMMING = "trimming"
    FINALIZING = "finalizing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED_EMPTY = "skipped_empty"
    FAILED_ORPHANED = "failed_orphaned"


TERMINAL_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.SKIPPED_EMPTY, JobStatus.FAILED_ORPHANED}
)


VALID_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.PENDING: frozenset({JobStatus.DOWNLOADING, JobStatus.FAILED, JobStatus.SKIPPED_EMPTY}),
    JobStatus.DOWNLOADING: frozenset({JobStatus.TRIMMING, JobStatus.FAILED}),
    JobStatus.TRIMMING: frozenset({JobStatus.FINALIZING, JobStatus.FAILED}),
    JobStatus.FINALIZING: frozenset({JobStatus.SUCCEEDED, JobStatus.FAILED}),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.SKIPPED_EMPTY: frozenset(),
    JobStatus.FAILED_ORPHANED: frozenset(),
}


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recording_uuid: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    meeting_id: Mapped[str] = mapped_column(Text, nullable=False)
    meeting_topic: Mapped[str | None] = mapped_column(Text)
    host_email: Mapped[str | None] = mapped_column(Text)
    entity: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default=JobStatus.PENDING.value)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    source_event: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    scratch_path: Mapped[str | None] = mapped_column(Text)
    output_path: Mapped[str | None] = mapped_column(Text)
    output_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # Durable path to the un-trimmed Zoom recording, kept so reviewers can
    # compare original vs trimmed in the admin UI.
    original_path: Mapped[str | None] = mapped_column(Text)
    original_bytes: Mapped[int | None] = mapped_column(BigInteger)
    input_duration_s: Mapped[float | None] = mapped_column(Float)
    output_duration_s: Mapped[float | None] = mapped_column(Float)
    trim_ratio: Mapped[float | None] = mapped_column(Float)
    fetch_batch_id: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_heartbeat: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    correlation_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Boolean kept for parity with old API surface; meaningless without notifier.
    notified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
