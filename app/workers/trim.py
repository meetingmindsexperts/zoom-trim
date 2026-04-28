"""Stage 2: run auto-editor on the downloaded recording.

Defaults: --margin 0.3sec --edit audio:threshold=0.04 (conservative for
medical content per §9.3). 60 min hard timeout, configurable per job.

auto-editor 25.x replaced the old --silent-threshold flag with the unified
`--edit METHOD:param=value` syntax. We keep the same effective threshold.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.db.session import session_scope
from app.lib.errors import (
    EntireRecordingSilentError,
    NoAudioTrackError,
    TrimTimeoutError,
    TrimToolError,
)
from app.logging_config import get_logger
from app.models.job import Job

log = get_logger(__name__)

# Cap re-encode bitrate so the trimmed output isn't massively bigger than the
# Zoom source. Zoom's gallery-view recordings sit around 700 kbps for 1440p;
# auto-editor's default re-encode targets a much higher bitrate which can
# inflate output 6× the input. 2 Mbps (libx264, AAC 128k) is a quality
# baseline that comfortably preserves clinical content while keeping output
# size sane. Override per-job via the re-trim form (CLAUDE.md §9.3).
DEFAULT_ARGS = [
    "--margin", "0.3sec",
    "--edit", "audio:threshold=0.04",
    "--video-codec", "libx264",
    "--video-bitrate", "2M",
    "--audio-bitrate", "128k",
]


def _output_path(input_path: Path) -> Path:
    return input_path.with_name(input_path.stem + ".trimmed.mp4")


def _run_auto_editor(
    input_path: Path, output_path: Path, extra_args: list[str], timeout: int
) -> tuple[int, str]:
    bin_path = shutil.which("auto-editor")
    if bin_path is None:
        raise TrimToolError("auto_editor_not_installed")
    cmd = [bin_path, str(input_path), *DEFAULT_ARGS, *extra_args, "-o", str(output_path)]
    log.info("trim.invoke", cmd=cmd, timeout=timeout)
    try:
        result = subprocess.run(  # noqa: S603 — explicit args, no shell
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise TrimTimeoutError(f"timeout={timeout}s") from e
    return result.returncode, result.stderr


def _media_duration(path: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return None
    rc = subprocess.run(  # noqa: S603
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    try:
        return float(rc.stdout.strip())
    except ValueError:
        return None


def trim_recording(job_id: uuid.UUID, extra_args: list[str] | None = None) -> None:
    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        scratch = Path(job.scratch_path or "")
    if not scratch.exists():
        raise TrimToolError("source_missing")

    timeout = settings.trim_timeout_seconds
    output = _output_path(scratch)

    rc, stderr = _run_auto_editor(scratch, output, extra_args or [], timeout)
    if rc != 0:
        lowered = stderr.lower()
        if "no audio" in lowered:
            raise NoAudioTrackError(stderr.strip()[:500])
        # auto-editor 25.x emits this when every audio segment is below the
        # threshold and there's nothing left to render. Classify it the same
        # as a zero-length output so operators can re-trim with a lower
        # threshold or the conservative preset (CLAUDE.md §9.3).
        if "empty audio timeline" in lowered or "empty timeline" in lowered:
            raise EntireRecordingSilentError(stderr.strip()[:500])
        raise TrimToolError(stderr.strip()[:500])

    if not output.exists() or output.stat().st_size == 0:
        raise EntireRecordingSilentError(str(output))

    in_dur = _media_duration(scratch)
    out_dur = _media_duration(output)
    ratio = (1.0 - (out_dur / in_dur)) if (in_dur and out_dur and in_dur > 0) else None

    # §9.3: detect VFR drift — output longer than input is a known auto-editor
    # failure mode. Treat as TrimToolError; the operator can re-trim manually.
    if in_dur and out_dur and out_dur > in_dur * 1.05:
        raise TrimToolError(f"output_longer_than_input in={in_dur} out={out_dur}")

    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        job.scratch_path = str(output)
        job.input_duration_s = in_dur
        job.output_duration_s = out_dur
        job.trim_ratio = ratio

    log.info(
        "trim.complete",
        job_id=str(job_id),
        input_duration_s=in_dur,
        output_duration_s=out_dur,
        trim_ratio=ratio,
    )
