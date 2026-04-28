"""Typed errors. Per CLAUDE.md §13: never throw bare Error / strings."""

from __future__ import annotations


class PipelineError(Exception):
    """Base for all pipeline failures."""

    code: str = "pipeline_error"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.code)


# --- Trigger / fetch layer --------------------------------------------------
class HmacError(PipelineError):
    code = "hmac_invalid"


class ZoomAPIError(PipelineError):
    code = "zoom_api_error"


class FetchBatchError(PipelineError):
    code = "fetch_batch_error"


class DuplicateRecordingError(PipelineError):
    code = "duplicate_recording"


# --- Download stage ----------------------------------------------------------
class DownloadTokenExpiredError(PipelineError):
    code = "token_expired"


class SourceGoneError(PipelineError):
    code = "source_gone"


class CorruptSourceError(PipelineError):
    code = "corrupt_source"


class UnreadableSourceError(PipelineError):
    code = "unreadable_source"


class InsufficientDiskError(PipelineError):
    code = "insufficient_disk"


class OversizedRecordingError(PipelineError):
    code = "oversized"


# --- Trim stage --------------------------------------------------------------
class TrimToolError(PipelineError):
    code = "trim_tool_error"


class TrimTimeoutError(PipelineError):
    code = "trim_timeout"


class NoAudioTrackError(PipelineError):
    code = "no_audio_track"


class NoVideoTrackError(PipelineError):
    code = "no_video_track"


class EntireRecordingSilentError(PipelineError):
    code = "entire_recording_silent"


# --- Finalize stage ----------------------------------------------------------
class FinalizeError(PipelineError):
    code = "finalize_error"


# --- Auth --------------------------------------------------------------------
class AuthError(PipelineError):
    code = "auth_error"


class ForbiddenError(AuthError):
    code = "forbidden"
