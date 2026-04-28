# Runbook: Fetch Batch Failed

## Symptoms
A scheduled `POST /jobs/fetch` returned 4xx/5xx, or the CLI `zoom-trim fetch` exited non-zero. No new jobs were enqueued.

## Triage
1. CloudWatch / Loki: filter on the `batch_id` in the response (or `fetch_batch.start` log line).
2. Check the response body / `error_code`:
   - `range_too_wide_max_31_days` — caller bug; chunk the range.
   - `to_date_before_from_date` — caller bug.
   - `hmac_invalid` / `timestamp_drift_*` — clock skew or rotated secret.
   - `zoom_api_error` — Zoom-side issue; status code in detail.
   - `token_expired` — S2S OAuth rejected; see `token-expired.md`.

## Diagnosis
- For `zoom_api_error`, the upstream HTTP status (in error_detail) tells you whether to retry (429, 5xx) or escalate (403 = scope/permission).
- A successful fetch with `enqueued=0` and `skipped_duplicate=N` is normal — every recording in the range was already processed.

## Remediation
1. Caller bugs: fix the inputs and re-call. The endpoint is safe to retry.
2. Auth/secret rotations: redeploy with the rotated `TRIGGER_HMAC_SECRET` and update the scheduler credential.
3. Zoom API outages: wait + retry. The pipeline never duplicates jobs (UNIQUE on `recording_uuid`), so retries are free.

## Postmortem template
See `_template.md`.
