# Runbook: Disaster Recovery — Mumbai → Singapore

## Preconditions
- Mumbai region unavailable (provider outage, AZ failure, etc.).
- Singapore cold standby is healthy (see `infra/terraform/dr/`).
- RPO target 1h; RTO target 4h.

## Procedure
1. **Promote RDS read replica** in `ap-southeast-1` to primary. AWS console → RDS → Promote.
2. Update `DATABASE_URL` in Singapore Secrets Manager.
3. Update DNS: `recordings.meetingmindsgroup.com` → Singapore ALB. TTL 60s.
4. Start the worker stack in Singapore: `terraform apply -var=region=ap-southeast-1 -var=mode=primary`.
5. Verify `/readyz` returns ready.
6. Update n8n's worker URL credential to the new ALB endpoint.
7. Drain Mumbai stack once DNS has propagated.

## Smoke test post-failover
- Synthetic job: enqueue the smallest fixture; verify SharePoint receives the trimmed file.
- Verify `audit_log` writes succeed (DB writable).

## Failback
Reverse procedure when Mumbai recovers, with a maintenance window.
