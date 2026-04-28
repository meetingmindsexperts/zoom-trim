"""Job state machine: only forward transitions allowed."""

from __future__ import annotations

import pytest

from app.models.job import VALID_TRANSITIONS, JobStatus


@pytest.mark.parametrize(
    "frm,to,allowed",
    [
        (JobStatus.PENDING, JobStatus.DOWNLOADING, True),
        (JobStatus.DOWNLOADING, JobStatus.TRIMMING, True),
        (JobStatus.TRIMMING, JobStatus.FINALIZING, True),
        (JobStatus.FINALIZING, JobStatus.SUCCEEDED, True),
        (JobStatus.PENDING, JobStatus.SUCCEEDED, False),
        (JobStatus.SUCCEEDED, JobStatus.PENDING, False),
        (JobStatus.FAILED, JobStatus.DOWNLOADING, False),
        (JobStatus.FINALIZING, JobStatus.DOWNLOADING, False),  # never backwards
    ],
)
def test_transitions(frm: JobStatus, to: JobStatus, allowed: bool) -> None:
    assert (to in VALID_TRANSITIONS[frm]) is allowed
