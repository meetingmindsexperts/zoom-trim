# Runbook: Failed Job

## Symptoms
A row in `jobs` has `status='failed'`. The admin UI shows the job in red. The `error_code` column points at the stage.

## Triage
1. Open the job in admin UI; copy the `correlation_id`.
2. CloudWatch / Loki: `correlation_id="<id>"` to pull every log line for the run.
3. Note the `error_code` — it maps to the table below.

## Diagnosis
| `error_code`              | Stage      | Most likely cause |
|---------------------------|------------|-------------------|
| `token_expired`           | download   | Zoom OAuth rejected; secret/scope changed. See `token-expired.md`. |
| `source_gone`             | download   | Recording deleted in Zoom before fetch. |
| `corrupt_source`          | download   | Zoom returned <1 MB or wrong size. |
| `unreadable_source`       | download   | ffprobe rejected the file. |
| `insufficient_disk`       | download   | Pre-flight failed (need 4× expected size free). See `disk-full.md`. |
| `oversized`               | download   | Recording exceeds `MAX_RECORDING_BYTES` (default 20 GB). |
| `no_audio_track`          | trim       | Combined-view export had no audio. |
| `entire_recording_silent` | trim       | auto-editor cut everything. |
| `trim_timeout`            | trim       | Hit per-job timeout. |
| `trim_tool_error`         | trim       | auto-editor non-zero exit; check stderr in detail. |
| `finalize_error`          | finalize   | Output dir not writable, or trimmed file vanished. |

## Remediation
1. **Transient causes** (`token_expired`, `corrupt_source`, intermittent `trim_tool_error`) — click "Retry" in admin UI (Editor or Manager).
2. **`oversized`** — Manager raises `MAX_RECORDING_BYTES` or accepts the skip.
3. **`trim_*`** — re-trim with custom params (Editor/Manager). Default is conservative; some content needs `--margin 0.5sec`.
4. **`finalize_error`** — check disk on `OUTPUT_DIR`, permissions, and free space. The trimmed file may still be in scratch.

## Postmortem template
See `_template.md`.
