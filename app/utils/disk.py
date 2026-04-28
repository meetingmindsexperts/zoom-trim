"""Disk-space guards for the scratch volume. CLAUDE.md §9.2."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from app.config import settings
from app.lib.errors import InsufficientDiskError
from app.logging_config import get_logger

log = get_logger(__name__)

# Pre-flight: require N× expected size free, per §9.2.
DISK_HEADROOM_MULTIPLIER = 4


def free_bytes(path: str | Path = settings.scratch_dir) -> int:
    return shutil.disk_usage(str(path)).free


def assert_free_for(expected_bytes: int, path: str | Path = settings.scratch_dir) -> None:
    required = expected_bytes * DISK_HEADROOM_MULTIPLIER
    available = free_bytes(path)
    if available < required:
        raise InsufficientDiskError(
            f"need {required} bytes, have {available} at {path}"
        )


def sweep_orphans(max_age_seconds: int = 24 * 3600) -> int:
    """Defence-in-depth: nuke scratch files older than max_age. §7.4."""
    deleted = 0
    cutoff = time.time() - max_age_seconds
    root = Path(settings.scratch_dir)
    if not root.exists():
        return 0
    for entry in root.iterdir():
        try:
            if entry.stat().st_mtime < cutoff:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    os.unlink(entry)
                deleted += 1
        except OSError as e:
            log.warning("scratch.sweep.skip", path=str(entry), error=str(e))
    return deleted
