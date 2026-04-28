# Runbook: Replay or Forgery Suspected

## Symptoms
Spike in 401s on `/webhooks/zoom` or `/jobs`. Repeated `webhook_stale` errors. Unusual source IPs in access logs.

## Triage
1. Pull last 24h of webhook receiver logs; group by source IP and `error`.
2. Confirm n8n's outbound IP is the only legitimate source.

## Diagnosis
- Stale timestamps from one IP → likely clock-skew or a legitimate retry storm.
- Stale + invalid signatures from many IPs → assume HMAC secret leaked or an actor is probing.

## Remediation (if leak suspected)
1. Rotate `N8N_WORKER_HMAC_SECRET` in Secrets Manager.
2. Update n8n credential to match.
3. Redeploy worker.
4. Audit `audit_log` for anomalous `principal_email` values in the same window.
5. Open a security ticket.

## Postmortem template
See `_template.md`.
