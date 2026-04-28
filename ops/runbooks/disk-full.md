# Runbook: Scratch Volume Full

## Symptoms
Jobs failing with `insufficient_disk`. Disk-usage alert >80%. `df -h /var/lib/zoom-trim/scratch` near 100%.

## Triage
1. SSH to the worker host.
2. `du -sh /var/lib/zoom-trim/scratch/*` — identify largest residents.
3. Check `jobs` table for any in `downloading`/`trimming` actively using files.

## Diagnosis
- Failed jobs leave behind partial downloads. Sweep should catch them after 24h, but a stuck sweeper or an unusually large recording can outpace cleanup.
- Disk size may be undersized for typical workload — re-evaluate.

## Remediation
1. Stop the worker (`docker compose stop worker`). Active jobs requeue on restart.
2. Run sweep manually: `docker compose exec app python -c "from app.utils.disk import sweep_orphans; print(sweep_orphans(0))"` (0 = nuke everything).
3. Confirm `df -h` recovered.
4. Restart worker.
5. If recurring: bump volume size in Terraform (`infra/terraform/`) and apply.

## Postmortem template
See `_template.md`.
