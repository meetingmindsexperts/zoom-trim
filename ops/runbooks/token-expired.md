# Runbook: Zoom or Graph Token Expired

## Symptoms
Repeated `token_expired` errors on download. Or Graph 401s logged on upload after a long-running job.

## Triage
1. Check Redis for cached tokens: `redis-cli -u $REDIS_URL GET zoom:s2s:access_token`.
2. Confirm Zoom S2S app is active in Zoom Marketplace (account admin).
3. Confirm Graph app registration secret is not within 7 days of expiry in Entra portal.

## Diagnosis
- A single `token_expired` is normal — Zoom rotates `download_token` after ~24h. The worker re-resolves automatically on the next attempt.
- Sustained failures across many jobs mean the **client credentials** themselves are bad: rotated, revoked, or scope removed.

## Remediation
1. `DEL zoom:s2s:access_token` and `DEL graph:client_credentials:token` to bust caches.
2. If still failing: rotate the affected client secret, push to Secrets Manager, redeploy.
3. After rotation, replay any queued jobs.

## Postmortem template
See `_template.md`.
