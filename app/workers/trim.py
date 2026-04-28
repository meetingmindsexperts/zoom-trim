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
    NoVideoTrackError,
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
    input_path: Path, output_path: Path, args: list[str], timeout: int
) -> tuple[int, str]:
    """Caller-controlled args. auto-editor 25.x rejects duplicate flags, so we
    don't auto-prepend DEFAULT_ARGS — pass the full arg list each time."""
    bin_path = shutil.which("auto-editor")
    if bin_path is None:
        raise TrimToolError("auto_editor_not_installed")
    cmd = [bin_path, str(input_path), *args, "-o", str(output_path)]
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


def _has_video_stream(path: Path) -> bool:
    """True iff the container has at least one decoded video stream.

    Zoom occasionally labels a recording as `shared_screen_with_speaker_view`
    (a video type) but delivers an audio-only MP4 — usually because the
    presenter never enabled their camera or screen share. auto-editor can't
    render a video output from audio-only input, so we surface this as
    `no_video_track` rather than the misleading `entire_recording_silent`.
    """
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return True  # can't tell; assume yes and let auto-editor decide
    rc = subprocess.run(  # noqa: S603
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return rc.stdout.strip() == "video"


# CLAUDE.md §9.3 conservative fallback: when the default threshold (0.04)
# judges the entire recording silent, retry with an essentially-zero
# threshold and a generous margin so any audible content survives. The
# encode flags are preserved across the retry; only the silence-detection
# inputs change.
_FALLBACK_ARGS = [
    "--margin", "0.5sec",
    "--edit", "audio:threshold=0.001",
    "--video-codec", "libx264",
    "--video-bitrate", "2M",
    "--audio-bitrate", "128k",
]


def _empty_timeline(stderr: str) -> bool:
    s = stderr.lower()
    return "empty audio timeline" in s or "empty timeline" in s


def _attempt_trim(
    scratch: Path, output: Path, args: list[str], timeout: int
) -> tuple[int, str]:
    rc, stderr = _run_auto_editor(scratch, output, args, timeout)
    if rc == 0 and output.exists() and output.stat().st_size > 0:
        return rc, stderr
    if rc == 0 and (not output.exists() or output.stat().st_size == 0):
        # Treat zero-byte output the same as the explicit empty-timeline error.
        return 1, "empty audio timeline (zero-length output)"
    return rc, stderr


def _ffmpeg_passthrough(scratch: Path, output: Path, timeout: int) -> bool:
    """Last-resort fallback when both auto-editor passes can't find audio
    above the noise floor. Stream-copy the source to the output filename so
    the pipeline produces *something* the operator can review.

    trim_ratio is set to 0 by the caller to signal "no trim happened".
    """
    bin_path = shutil.which("ffmpeg")
    if bin_path is None:
        return False
    cmd = [bin_path, "-y", "-i", str(scratch), "-c", "copy", str(output)]
    log.info("trim.ffmpeg_passthrough.invoke", cmd=cmd)
    try:
        result = subprocess.run(  # noqa: S603
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        return False
    return (
        result.returncode == 0
        and output.exists()
        and output.stat().st_size > 0
    )


def trim_recording(job_id: uuid.UUID, extra_args: list[str] | None = None) -> None:
    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.id == job_id)).one()
        scratch = Path(job.scratch_path or "")
    if not scratch.exists():
        raise TrimToolError("source_missing")

    if not _has_video_stream(scratch):
        raise NoVideoTrackError(
            "Zoom delivered an audio-only file under a video recording_type — "
            "the presenter likely never enabled camera or screen share. "
            "The original audio is preserved at original_path."
        )

    timeout = settings.trim_timeout_seconds
    output = _output_path(scratch)

    primary_args = [*DEFAULT_ARGS, *(extra_args or [])]
    rc, stderr = _attempt_trim(scratch, output, primary_args, timeout)
    if rc != 0:
        lowered = stderr.lower()
        if "no audio" in lowered:
            raise NoAudioTrackError(stderr.strip()[:500])
        if _empty_timeline(stderr):
            # Conservative-preset retry: if every segment was below 0.04, try
            # 0.001. For most "quiet but not actually silent" recordings this
            # turns the whole file into one big "loud" segment.
            log.warning(
                "trim.empty_timeline.retry_conservative",
                job_id=str(job_id),
                first_pass_stderr=stderr.strip()[:200],
            )
            if output.exists():
                output.unlink()
            rc2, stderr2 = _attempt_trim(scratch, output, _FALLBACK_ARGS, timeout)
            if rc2 == 0:
                stderr = stderr2
            else:
                # Both threshold passes failed — recording's audio is below
                # auto-editor's detection floor. Pass-through copy so the
                # operator at least gets a reviewable file; trim_ratio=0
                # makes "no trim happened" explicit in the UI.
                log.warning(
                    "trim.passthrough.fallback",
                    job_id=str(job_id),
                    reason="audio below noise floor; auto-editor cannot detect speech",
                )
                if output.exists():
                    output.unlink()
                if not _ffmpeg_passthrough(scratch, output, timeout):
                    raise EntireRecordingSilentError(
                        stderr2.strip()[:500] or "no_audio_above_floor"
                    )
        else:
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
