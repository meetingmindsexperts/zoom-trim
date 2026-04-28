# Runbook: Right-to-Erasure Request (PDPL/GDPR)

## Trigger
A data subject (HCP, attendee) requests deletion of their content from a recording.

## Procedure
1. Manager or Admin only.
2. Locate the job(s) by recording UUID, meeting ID, or date+topic in admin UI.
3. Click "Delete" — this performs:
   - Graph API DELETE on the SharePoint drive item.
   - Soft-delete on `jobs` row (sets `disabled_at`, retains audit trail).
4. Capture the requester's identity, the legal basis, and the actioning admin in the audit log (auto-recorded).
5. Send confirmation to the requester within 30 days (PDPL window).

## What is *not* deleted
- The audit_log row for the deletion itself (retained 7 years per §7.5).
- Any backups older than 24 hours, until the next backup retention cycle (document this in your reply to the requester — required by PDPL transparency).

## What you must NOT do
- Truncate or update the audit_log table to remove the trail.
- Delete from the database directly via psql to bypass the admin UI flow.
