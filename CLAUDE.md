# CLAUDE.md — Zoom Recording Trim & Archive Pipeline

> Single source of truth for development, deployment, and operation of the Zoom → auto-editor → local-output pipeline. Every contributor (human or AI agent) reads this before writing code.

---

## 1. Project Overview

**Purpose.** Capture Zoom cloud recordings (speaker view + screen share, with gallery-view fallback for panel discussions) — either reactively via Zoom's `recording.completed` webhook *or* on demand via a date-range pull — remove silence and dead air using `auto-editor`, and place the processed videos in a local output directory. The trimmed video *is* the deliverable, but the un-trimmed source is preserved alongside it (`original_path`) so reviewers can compare in-browser and re-trim if needed. The admin UI exposes inline video players + download endpoints for both.

**Owner.** Krishna Pallapolu, Development Manager, Meeting Minds Group.

**Operating context.** Healthcare events across the GCC (UAE, Saudi Arabia, Bahrain, Qatar). Recordings may contain HCP names, sponsor/brand mentions, and unscripted speech that may include PII. Treat all recording content as sensitive by default.

**End users.** Four named principals:

| Role | Capabilities |
|------|--------------|
| Video Editor | View jobs, retry failed jobs, re-trim with custom parameters, download original + trimmed |
| Development Manager (Krishna) | Full admin: all of the above + reprocess, delete, configuration, audit log access |
| Boss / Director | Read-only dashboard: job status, recent activity, failures |
| One Admin | Same as Krishna |

There are no anonymous or external users. Every action is attributable to a named principal via SSO or a long-lived API key tied to a person.

**Scope boundary.** This system handles ingest → trim → emit-processed-video. Ingest is dual-path: (a) Zoom webhook (live) and (b) `/jobs/fetch` date-range pull (backfill / catch-up). Both paths converge on the same `jobs` table and the same RQ pipeline. The system does **not** edit content beyond silence removal, generate transcripts, upload to any external store, or notify any external system. Transcript generation, content redaction, and SharePoint/cloud upload are explicit non-goals — the tool exists to produce a trimmed file and stop.

---

## 2. Architecture

```
   ┌─────────────┐                              ┌──────────────┐
   │ Zoom Cloud  │── recording.completed ──────▶│              │
   └─────────────┘  (signed, x-zm-signature)    │              │
                                                │              │
   ┌─────────────┐                              │   FastAPI    │     ┌──────────────┐
   │ CLI / cron  │── POST /jobs/fetch ─────────▶│              │────▶│  PostgreSQL  │
   │ (backfill)  │  (signed, x-trigger-*)       │   :8080      │     │   jobs       │
   └─────────────┘                              │              │     └──────────────┘
                                                │              │
                                                └──────┬───────┘
                                                       │ enqueue
                                                       ▼
                                                ┌──────────────┐
                                                │  Redis (RQ)  │
                                                └──────┬───────┘
                                                       │
                                                       ▼
                                                ┌──────────────────────────────┐
                                                │ RQ worker                    │
                                                │ download → trim → finalize   │──▶ OUTPUT_DIR/*.mp4
                                                └──────────────────────────────┘

                                                Admin UI: GET /admin/jobs
                                                Download: GET /jobs/{id}/download
```

**Two ingest paths, one pipeline:**

1. **Webhook (live).** Zoom POSTs `recording.completed` to `/webhooks/zoom`. We verify the `x-zm-signature` header, parse `recording_files`, pick the preferred file type, and enqueue a job. URL-validation challenges (`endpoint.url_validation`) are handled inline with a sub-3s response.
2. **Fetch (backfill).** A caller POSTs a date range to `/jobs/fetch`, signed with `TRIGGER_HMAC_SECRET`. The service pages through Zoom's recordings endpoint and enqueues one job per new recording. Idempotent — duplicates are silently skipped via the UNIQUE constraint on `recording_uuid`.

Both paths insert into the same `jobs` table and push to the same RQ queue. The worker is unaware of how the job got there.

**Component responsibilities.** The FastAPI service exposes the webhook receiver, the trigger endpoint, the admin UI, and `/jobs/{id}/download`. The RQ worker is a single-purpose CPU-bound process: take a job_id, produce a trimmed file. State (jobs, audit log, configuration) lives in PostgreSQL. Redis backs the queue and short-lived OAuth-token caches.

**Why split worker from API.** ffmpeg/auto-editor will pin a CPU core for minutes per job. Running it in the same process as the HTTP listener starves health checks and admin requests. Separation also lets the worker scale horizontally.

---

## 3. Tech Stack

| Layer | Choice | Rationale |
|-------|--------|-----------|
| Language | Python 3.12 | auto-editor is Python-native; ffmpeg bindings mature |
| Web framework | FastAPI | Type-safe, async, Pydantic v2 validation |
| Job queue | RQ (Redis Queue) | Simpler than Celery, sufficient for our throughput |
| Database | PostgreSQL 16 | Job state, audit log, config |
| Cache/Queue broker | Redis 7 | Queue + rate limiter + token cache |
| Auth (admin UI) | OIDC via Microsoft Entra ID | MM Group's existing identity provider; no new SSO surface |
| Frontend | HTMX + Jinja2 | Minimal JS surface, auditable; four users do not need an SPA |
| Container | Docker + docker-compose | Portable across Hostinger VPS and EC2 Mumbai |
| Orchestration target | docker-compose initially; ECS Fargate when load justifies | |
| Observability | structlog (JSON) + OpenTelemetry traces + Prometheus metrics | |
| Secrets | AWS Secrets Manager (prod) / `.env` (local only) | Never in git, never in image layers |

**Versions are pinned in `pyproject.toml` and `requirements.lock`.** Dependabot runs weekly; security updates applied within 7 days of disclosure.

---

## 4. Repository Structure

```
zoom-trim/
├── CLAUDE.md                    # This file
├── README.md                    # Quickstart for humans
├── pyproject.toml
├── requirements.lock
├── docker-compose.yml           # Local dev
├── docker-compose.prod.yml      # Production overrides
├── Dockerfile
├── .env.example                 # Documented; never commit real .env
├── .github/
│   └── workflows/
│       ├── ci.yml               # Test + lint + security scan
│       └── deploy.yml
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI entrypoint
│   ├── config.py                # Pydantic settings
│   ├── logging_config.py        # structlog setup
│   ├── auth/
│   │   ├── oidc.py              # Entra ID OIDC flow
│   │   ├── api_keys.py          # HMAC for headless trigger callers
│   │   └── rbac.py              # Role checks
│   ├── api/
│   │   ├── jobs.py              # POST /jobs/fetch, GET /jobs/{id}, /download
│   │   ├── webhooks.py          # POST /webhooks/zoom (Zoom → us)
│   │   ├── admin.py             # Admin UI routes
│   │   └── health.py            # /healthz, /readyz
│   ├── workers/
│   │   ├── pipeline.py          # Orchestrates download → trim → upload
│   │   ├── download.py          # Zoom MP4 fetcher
│   │   ├── trim.py              # auto-editor wrapper
│   │   └── finalize.py          # Move trimmed file to OUTPUT_DIR
│   ├── integrations/
│   │   ├── zoom.py              # Zoom API client (S2S OAuth)
│   ├── models/
│   │   ├── job.py
│   │   ├── audit.py
│   │   └── user.py
│   ├── db/
│   │   ├── session.py
│   │   └── migrations/          # Alembic
│   ├── ui/
│   │   ├── templates/           # Jinja2
│   │   └── static/
│   └── utils/
│       ├── correlation.py       # Correlation ID middleware
│       ├── secrets.py           # Secret resolution (env/Secrets Manager)
│       └── disk.py              # Disk space guards
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
└── ops/
    ├── runbooks/
    │   ├── failed-job.md
    │   ├── disk-full.md
    │   └── token-expired.md
    └── grafana/
        └── dashboards/
```

---

## 5. Setup & Development Commands

```bash
# First-time setup
cp .env.example .env             # Fill in dev secrets
docker compose up -d postgres redis
docker compose run --rm app alembic upgrade head

# Daily dev loop
docker compose up                # App on :8080, Redis on :6379, PG on :5432
docker compose logs -f app

# Run a single job manually (dev)
docker compose exec app python -m app.cli enqueue \
  --recording-id <zoom_recording_uuid> \
  --download-url <url> \
  --download-token <token>

# Tests
docker compose run --rm app pytest -v
docker compose run --rm app pytest --cov=app --cov-fail-under=80

# Lint / typecheck / security
docker compose run --rm app ruff check .
docker compose run --rm app mypy app/
docker compose run --rm app bandit -r app/
docker compose run --rm app pip-audit

# Migrations
docker compose run --rm app alembic revision --autogenerate -m "description"
docker compose run --rm app alembic upgrade head
```

**Pre-commit hooks** run `ruff`, `mypy`, `bandit`, and `detect-secrets`. CI re-runs all of them and additionally runs Trivy against the built image.

---

## 6. Configuration & Secrets

All configuration goes through `app/config.py` (Pydantic `BaseSettings`). Three resolution layers, highest precedence first: environment variables → AWS Secrets Manager (production only) → `.env` (development only).

**Required secrets:**

| Key | Source | Rotation |
|-----|--------|----------|
| `ZOOM_S2S_CLIENT_ID` / `ZOOM_S2S_CLIENT_SECRET` | Secrets Manager | 90 days |
| `ZOOM_WEBHOOK_SECRET_TOKEN` | Secrets Manager | 90 days |
| `TRIGGER_HMAC_SECRET` | Secrets Manager | 30 days |
| `ZOOM_WEBHOOK_SECRET_TOKEN` | Secrets Manager | 90 days (rotated alongside S2S) |
| `DATABASE_URL` | Secrets Manager | per RDS rotation |
| `REDIS_URL` | Secrets Manager | per ElastiCache rotation |
| `SESSION_SECRET_KEY` | Secrets Manager | 30 days |

**Hard rules:**

- Never log a secret. Logger has a redaction filter; if you add a new secret-bearing field, add it to `LOGGING_REDACT_KEYS`.
- Never bake secrets into the Docker image. The image is non-secret; secrets are injected at runtime.
- Never commit `.env`. `.gitignore` enforces this; pre-commit `detect-secrets` is a second line.
- Bearer tokens (Zoom S2S access token) are stored only in Redis with TTL ≤ token lifetime, never on disk, never in the database. We never persist Zoom's per-recording `download_token` — it is short-lived and re-resolved per job.

---

## 7. Security Requirements

Security is non-negotiable. Every PR must explicitly answer "what new attack surface does this add?" in the description.

### 7.1 Authentication & Authorization

**Admin UI:** OIDC against Entra ID. Sessions are HTTP-only, Secure, SameSite=Lax, signed and encrypted. Idle timeout 30 minutes, absolute timeout 8 hours.

**Headless trigger callers → API:** HMAC-SHA256 on `/jobs/fetch`. Caller signs each request with `TRIGGER_HMAC_SECRET`; the worker rejects any request older than 5 minutes (replay window). Used by cron, scheduler, or any backfill caller.

**Zoom → API (webhooks):** HMAC-SHA256 with Zoom's own scheme. Header `x-zm-signature` carries `v0=<hmac>`, computed over `v0:{x-zm-request-timestamp}:{raw_body}` using `ZOOM_WEBHOOK_SECRET_TOKEN`. URL validation challenges (`endpoint.url_validation`) are responded to with `HMAC-SHA256(plainToken, secret)` as hex within 3 seconds. Both schemes co-exist — they sign different endpoints.

**Worker → Zoom:** Server-to-Server OAuth. Tokens cached in Redis with TTL = token expiry minus 60s safety margin.

**RBAC matrix:**

| Action | Editor | Manager | Boss | Admin |
|--------|:------:|:-------:|:----:|:-----:|
| View job list | ✓ | ✓ | ✓ | ✓ |
| View job detail | ✓ | ✓ | ✓ | ✓ |
| Retry failed job | ✓ | ✓ |   | ✓ |
| Re-trim with custom params | ✓ | ✓ |   | ✓ |
| Delete job + artifacts | | ✓ |   | ✓ |
| View audit log | | ✓ | ✓ | ✓ |
| Manage users | | ✓ |   | ✓ |
| Edit configuration | | ✓ |   | ✓ |
| Rotate API keys | | ✓ |   | ✓ |

Role mapping is via Entra ID security groups, not hardcoded emails. Group changes propagate within one session refresh.

### 7.2 Replay Protection

Three layers:

1. **HMAC + 5-min replay window** on both `/jobs/fetch` (TRIGGER_HMAC_SECRET) and `/webhooks/zoom` (ZOOM_WEBHOOK_SECRET_TOKEN).
2. **UNIQUE constraint on `recording_uuid`** in `jobs`. Whether a recording arrives via Zoom retrying its webhook or via a re-run of `/jobs/fetch`, the second insert silently rolls back. Webhook handler returns `{"status":"duplicate"}`; fetch counts it under `skipped_duplicate`.
3. **CRC challenge response is signature-free by design** — it's how Zoom verifies *us*, not the other way around. The `endpoint.url_validation` event has no `x-zm-signature` header; we respond with `HMAC-SHA256(plainToken, secret)` and Zoom validates that against its own copy of the secret.

### 7.3 Network Exposure

The webhook receiver (`/webhooks/zoom`) **is** internet-facing — it has to be, for Zoom to reach it. Everything else (admin UI, `/jobs/fetch`, `/jobs/{id}/download`) sits behind the same TLS termination but is gated by either OIDC session, HMAC, or both. In production: ALB / nginx with strict CSP, WAF rules limiting `/webhooks/zoom` to Zoom's published IP ranges. In dev: a tunnel (ngrok/cloudflared) exposes only port 8080 of the local host.

The admin UI sits behind nginx (or ALB in production) with TLS 1.2+, HSTS preload, and a strict CSP that disallows inline scripts. HTMX is loaded from the same origin.

### 7.4 Data Handling & Residency

**PDPL/GDPR posture.** GCC PDPL classifies recording content as personal data when identifiable. Two implications:

1. The host running this worker must be located in an EU or GCC region. The deliverable lands in `OUTPUT_DIR` on that same host; do not mount `OUTPUT_DIR` from a non-compliant region.
2. The worker's scratch and output volumes must be encrypted at rest. On EC2: EBS with KMS. On Hostinger VPS: LUKS-encrypted volumes mounted to `/var/lib/zoom-trim/{scratch,output}`.

**Retention.** Scratch files are deleted as part of finalize (the trimmed file is moved out of scratch). On job failure, the partial scratch file is left for forensic inspection until a periodic sweep removes anything in `/scratch` older than 24 hours. `OUTPUT_DIR` is the durable store; retention there is operator-driven (default: keep indefinitely).

**Right to erasure.** Manual process for v1: admin deletes a job in the admin UI, which triggers a filesystem unlink on the corresponding `output_path` plus a database soft-delete with reason. Audit log retains the action for 7 years. Document this in `ops/runbooks/erasure-request.md`.

### 7.5 Audit Logging

Separate from application logs. Every privileged action writes one row to the `audit_log` table:

```
audit_log(
  id, ts, principal_id, principal_email, action,
  resource_type, resource_id, before_state_jsonb,
  after_state_jsonb, ip, user_agent, correlation_id
)
```

Append-only at the application layer; database role for the worker has `INSERT` but not `UPDATE/DELETE` on this table. Backups daily to a separate S3 bucket with object lock (compliance mode, 7 years).

### 7.6 Dependency & Supply Chain

- `pip-audit` and Trivy run in CI on every build.
- Container base image is `python:3.12-slim` from Docker Hub, pinned by digest, rebuilt weekly.
- `auto-editor` and `ffmpeg` are pinned to specific versions; bumps require a regression test pass on a fixture set of healthcare event recordings.

---

## 8. Logging Requirements

Logs are the primary debugging surface and the primary audit surface. Treat them as a feature, not a side effect.

### 8.1 Format & Transport

All logs are structured JSON to stdout (Twelve-Factor). Container runtime ships them to CloudWatch (EC2) or to the Hostinger logging stack via Vector. A single log line:

```json
{
  "ts": "2026-04-28T14:32:11.123Z",
  "level": "INFO",
  "logger": "app.workers.trim",
  "msg": "auto-editor completed",
  "correlation_id": "01HW2X...",
  "job_id": "job_abc123",
  "recording_uuid": "zoom-uuid",
  "principal": "system",
  "duration_ms": 184523,
  "input_duration_s": 3601.4,
  "output_duration_s": 2834.8,
  "trim_ratio": 0.21,
  "exit_code": 0
}
```

### 8.2 Correlation ID

Every fetch trigger generates a ULID correlation ID. It travels through:
- HTTP header `x-correlation-id` to the worker
- Job record in PostgreSQL
- Every log line in this request's call stack (via contextvars)
- Outbound calls to Zoom (logged but not propagated — Zoom's API doesn't accept it)
- The job row in PostgreSQL (`jobs.correlation_id`)

One ID per recording event from end to end. This is the operator's single search key in CloudWatch / Loki.

### 8.3 Log Levels

| Level | Use |
|-------|-----|
| DEBUG | Disabled in production. Used locally for ffmpeg/auto-editor argument dumps. |
| INFO | State transitions, external API calls (start + end + duration), successful operations. |
| WARN | Recoverable anomalies: retries, throttling backoffs, near-disk-full conditions, unusual but valid data. |
| ERROR | Job failures, exceptions, anything requiring human attention. Includes stack trace. |
| CRITICAL | System-wide failures: database unavailable, secret resolution failed at boot, auth provider down. Pages on-call. |

### 8.4 Mandatory Logged Events

- Every fetch trigger received (`fetch_batch.start` / `fetch_batch.complete`)
- Every webhook received (`webhook.zoom.url_validation`, `webhook.zoom.enqueued`, `webhook.zoom.duplicate`, `webhook.zoom.ignored`)
- Every job state transition: `pending → downloading → trimming → finalizing → succeeded/failed`
- Every external API call: `zoom.oauth.refresh`, `zoom.list_recordings.done`, `zoom.recording.fetch`, `zoom.download.start`, `zoom.download.end`. Duration in ms, response status, payload size where relevant.
- Every authentication event: login, logout, failure, role check denial.
- Every privileged action (also goes to `audit_log`).
- Disk usage at job start and end.
- Every retry with attempt number and reason.

### 8.5 Forbidden in Logs

Never log: trigger HMAC signatures, Zoom webhook signatures (`x-zm-signature`), OAuth access tokens, OAuth refresh tokens, Zoom `download_token`, session cookies, password fields, `Authorization` headers in any form, full request bodies that may contain PII.

The structlog processor `redact_secrets` runs on every record and replaces matching keys with `***REDACTED***`. CI has a test that asserts a known-secret string never appears in captured log output.

### 8.6 Retention

Application logs: 90 days hot, 1 year cold. Audit logs: 7 years, immutable storage.

---

## 9. Edge Cases

This section is the operational truth. Every case here must have a corresponding test or a documented manual handling procedure.

### 9.1a Webhook Layer (`POST /webhooks/zoom`)

| Case | Handling |
|------|----------|
| URL validation challenge on registration | Respond with `{plainToken, encryptedToken=HMAC-SHA256(plainToken, secret)}` within 3s. Tested in `tests/integration/test_zoom_webhook.py`. |
| Invalid HMAC signature | Return 401, log WARN. Do not enqueue. |
| Stale timestamp (>5 min) | Return 401, log WARN. Possible replay or clock skew. |
| `recording.completed` with no MP4 files | Return `{"status":"skipped_empty"}`, log INFO, do not enqueue. |
| Multiple recording_files in one event | Pick first match from `ZOOM_PREFERRED_FILE_TYPES`. If absent, return `{"status":"no_preferred_type"}`. |
| Duplicate `recording_uuid` (Zoom retried) | UNIQUE constraint trips; return `{"status":"duplicate"}`. |
| Unhandled event type (e.g. `meeting.started`) | Return `{"status":"ignored"}` so Zoom doesn't retry indefinitely. |
| `download_token` from event payload | Never persisted. We re-resolve via S2S OAuth at job start (Zoom rotates them ~24h). |

### 9.1b Fetch Layer (`POST /jobs/fetch`)

| Case | Handling |
|------|----------|
| Invalid HMAC signature | Return 401, log WARN. Tested in `tests/integration/test_fetch_endpoint.py`. |
| Stale timestamp (>5 min) | Return 401, log WARN. Possible replay or clock skew. |
| `to_date < from_date` | Return 400 `to_date_before_from_date`. |
| Range > 31 days | Return 400 `range_too_wide_max_31_days` — Zoom's API rejects beyond ~1 month. |
| Zoom returns 401 | Bubble up as `token_expired`; OAuth secret rotated or revoked. See `token-expired.md`. |
| Zoom returns 5xx | Bubble up as `zoom_api_error`. Caller may retry; the endpoint is idempotent. |
| Duplicate `recording_uuid` | UNIQUE constraint causes the insert to roll back; counted as `skipped_duplicate`. |
| Meeting has no MP4 files | Counted as `skipped_no_video`. No job is created. |
| Pagination | Honoured via `next_page_token` until exhausted. Page size 300 (Zoom max). |

### 9.2 Download Stage

| Case | Handling |
|------|----------|
| `download_token` expired (Zoom rotates ~24h) | Catch 401, refresh via `recording_id`, retry once. If still fails, fail job with `token_expired`. |
| Recording deleted from Zoom before download | 404 from Zoom. Mark job `source_gone`, notify. |
| Network interruption mid-download | Resumable download with `Range` header. Up to 5 retries with exponential backoff (1s, 2s, 4s, 8s, 16s). Verify Content-Length on completion. |
| Disk full during download | Pre-flight check: require 4× expected file size free. If pre-flight fails, fail job with `insufficient_disk`. If runtime ENOSPC, fail with same code, alert CRITICAL. |
| File arrives with size 0 or below 1MB | Sanity check: any "recording" under 1MB is treated as failed by Zoom. Fail job with `corrupt_source`. |
| File arrives but mediainfo can't parse it | Fail with `unreadable_source`. Preserve file in quarantine for 7 days for inspection. |
| Recording is unexpectedly long (>4 hours) | Continue, but log WARN. Trim may take 30+ minutes. |
| Filename in Zoom contains special chars or path traversal | Generate our own filename: `{meeting_id}_{recording_uuid}.mp4`. Never use Zoom-provided filename for filesystem paths. |

### 9.3 Trim Stage

| Case | Handling |
|------|----------|
| `auto-editor` exits non-zero | Capture stderr, log ERROR, fail job with reason. Common cause: missing audio track. |
| `auto-editor` produces zero-length output | Means it judged the entire recording silent. Fall back to "conservative" preset (trim only leading/trailing silence). If still zero-length, fail with `entire_recording_silent`. |
| Output longer than input (known auto-editor edge case with VFR sources) | Detect via mediainfo. If output > input × 1.05, treat as failure, fall back to ffmpeg-only conservative trim. |
| Recording has no audio track | auto-editor cannot determine cuts. Fail with `no_audio_track`, notify reviewer. |
| Recording has multiple audio tracks (rare for Zoom but possible for combined views) | Mix down to mono via ffmpeg first, then run auto-editor on the mixdown. Final output keeps original tracks. |
| Variable frame rate causes A/V drift | Re-encode to constant 30fps before auto-editor. Standard pipeline; not an exception path. |
| Process killed by OOM | Job retries automatically (up to 2 retries). After that, fail with `oom_killed` and require operator action to bump container memory. |
| Process exceeds 60-minute timeout | Kill with SIGTERM, then SIGKILL after 10s grace. Fail with `trim_timeout`. Long meetings may legitimately need longer; configurable per job by Editor/Manager via re-trim form. |
| Concurrent jobs saturate CPU | RQ worker concurrency capped at `max(1, CPU_COUNT - 1)`. Excess jobs queue. Queue depth >20 alerts WARN. |
| Healthcare-specific concern: cuts during clinical pauses change meaning | "Standard" preset is configurable per job. Default `--margin 0.3sec --silent-threshold 0.04` is conservative enough for medical content. Editor can re-trim with custom parameters; the diff is shown in the UI before re-upload. |

### 9.4 Finalize Stage (move to OUTPUT_DIR)

| Case | Handling |
|------|----------|
| Trimmed file missing on entry | Fail with `finalize_error` and detail `source_missing_or_empty`. The trim stage failed silently — investigate via `correlation_id`. |
| `OUTPUT_DIR` does not exist | Created on first finalize via `os.makedirs(..., exist_ok=True)`. |
| `OUTPUT_DIR` not writable | `OSError` propagates as `finalize_error`. Operator must fix permissions / mount. |
| Same-filesystem move | Atomic rename — no partial-file race. Default when scratch + output are sibling paths. |
| Cross-filesystem move | `shutil.move` does copy-then-delete. Concurrent readers still see only the fully-written file at `output_path`. |
| Output naming collision | Filename pattern `{YYYY-MM-DD}_{meeting_id}_{recording_uuid_tail}.mp4` is collision-resistant by construction. |

### 9.5 Concurrency & State

| Case | Handling |
|------|----------|
| Two fetch calls cover the same recording simultaneously | DB unique constraint on `recording_uuid` causes one insert to fail; the loser counts it as `skipped_duplicate` and exits. |
| Worker restarts mid-job | RQ has the job in Redis. On restart, in-flight jobs are detected as `started > 60s` and requeued once. Idempotency on every stage: download resumes from `Range`, finalize is a single atomic move. |
| Database unavailable at job start | Fail fast, RQ retries with backoff. After 3 failures, dead-letter. |
| Redis unavailable | Worker refuses new jobs. Health check returns unhealthy. The trigger endpoint returns 503; callers should back off and retry. |
| Two operators try to retry the same job | Optimistic lock on job version. Second update returns 409. UI shows refresh prompt. |
| Job stuck in `running` because process crashed without updating state | Heartbeat: each worker updates `last_heartbeat` every 30s. A sweeper marks `running` jobs with stale heartbeats as `failed_orphaned` after 5 minutes. |

### 9.6 Notification & Callback

| Case | Handling |
|------|----------|
| Caller polls `GET /jobs/{id}` before pipeline finishes | Returns the current status; no special handling required. |
| Caller polls `GET /jobs/{id}/download` before `SUCCEEDED` | Returns 409 `not_ready`. |
| `output_path` references a file that was deleted out-of-band | Returns 410 `output_missing`. |

### 9.7 Admin UI

| Case | Handling |
|------|----------|
| User in Entra ID not in any of the four security groups | Login succeeds (OIDC) but RBAC denies all actions. UI shows "no access; contact admin". Logged WARN. |
| Session hijack via stolen cookie | HTTP-only + Secure + SameSite + short rotation. Server-side session store keyed by random ID; revocable. Logout invalidates server-side. |
| CSRF on state-changing actions | Per-form anti-CSRF token. HTMX requests include token in header. |
| User downloads trimmed recording | Audit log entry. Egress is via `GET /jobs/{id}/download` which streams the file from `OUTPUT_DIR`. The original (untrimmed) recording is never persisted past the scratch volume. |
| Concurrent edit of same job by two operators | Optimistic lock as above. |

### 9.8 Boundary & Limit Edge Cases

| Case | Handling |
|------|----------|
| Recording exactly at 0 bytes from Zoom (rare but observed) | Fail with `corrupt_source`. |
| Recording over 100 GB | Outside design parameters. Hard limit configurable. Default 20 GB; reject larger with `oversized`. |
| Meeting topic empty | Fall back to `meeting_id` for filename. |
| Time zones in meeting metadata | Always store UTC in DB. Display in viewer's preferred TZ in UI. |
| DST transitions during a meeting | Zoom provides UTC start/end; not a problem at our layer. |
| Multi-byte filename characters (Arabic for GCC events) | Topic is metadata only; output filename uses ASCII (`{date}_{meeting_id}_{uuid_tail}.mp4`). UTF-8 strings persist in `meeting_topic` for the UI. |
| Clock skew between worker and Zoom | NTP on host. Timestamp validation has 5-min window. |

---

## 10. Testing Strategy

| Test type | Coverage target | Notes |
|-----------|-----------------|-------|
| Unit | 80% lines, 70% branches | All pure functions, all parsers, RBAC matrix |
| Integration | All external integrations mocked | Zoom client, RQ, DB |
| Contract | Zoom recordings-list response shape | Recorded fixtures from real responses (with secrets scrubbed) |
| End-to-end | Critical paths only | Run nightly in staging against a Zoom developer account |
| Security | OWASP ASVS L2 checks via Bandit + custom tests | Auth, authz, injection, SSRF, secret leakage |
| Load | 10 concurrent recordings, 1 hour each | Establish baseline; rerun on dependency upgrades |
| Regression fixtures | Library of 12 healthcare event recordings of varying length, audio quality, languages | Ensures auto-editor upgrades don't change output materially |

PRs that change the trim pipeline must include before/after metrics on the regression fixtures (input duration, output duration, trim ratio per fixture).

---

## 11. Deployment

### 11.1 Environments

| Env | Host | Purpose |
|-----|------|---------|
| Local | Developer machine via docker-compose | Iteration |
| Staging | Single EC2 t3.large in Mumbai | Pre-prod validation, nightly E2E |
| Production | EC2 c7i.xlarge in Mumbai (primary), Singapore (DR cold standby) | |

Disaster recovery: cold standby in Singapore (ap-southeast-1). RDS multi-region read replica. Recovery time objective 4 hours, recovery point objective 1 hour. DR drill quarterly.

### 11.2 Deployment Process

1. Merge to `main` triggers CI: tests, lint, security scan, image build, image push to ECR with git SHA tag.
2. Manual approval to staging.
3. Staging smoke tests (automated) + 24-hour soak.
4. Manual approval to production.
5. Blue-green via ECS or systemd unit swap on EC2. Worker drains queue before stop (max 60-min wait).
6. Post-deploy verification: synthetic job with a tiny test recording.

### 11.3 Rollback

Image tags are immutable. Rollback = redeploy previous tag. Database migrations are forward-only by default; destructive migrations require a paired rollback migration and a maintenance window.

---

## 12. Operational Runbook

`ops/runbooks/` contains a markdown file per known incident class. Required runbooks for v1:

- `failed-job.md` — diagnosing why a single job failed, common causes by error code.
- `fetch-failed.md` — diagnosing a failed `/jobs/fetch` call.
- `disk-full.md` — emergency cleanup, scratch volume sweep.
- `token-expired.md` — manual Zoom token refresh.
- `replay-attack-suspected.md` — what to investigate, what to rotate.
- `auto-editor-upgrade.md` — regression fixture procedure.
- `erasure-request.md` — PDPL data subject deletion workflow.
- `dr-failover.md` — Mumbai → Singapore promotion procedure.

Each runbook follows the same template: Symptoms / Triage / Diagnosis / Remediation / Postmortem template.

### 12.1 SLOs (initial, to be tuned)

| Metric | Target |
|--------|--------|
| Fetch trigger → finalize completion (P50) | < 1.5× recording duration |
| Fetch trigger → finalize completion (P99) | < 3× recording duration |
| Job success rate | ≥ 98% (excluding `corrupt_source` and `source_gone`) |
| Admin UI availability | 99.5% |

### 12.2 Alerting

Page on: critical/error logs, job success rate < 95% over 1h, queue depth > 50 for >10m, disk > 80%, any auth provider 5xx burst.
Notify (no page) on: token rotation due, dependency CVE published, throttling backoffs > 5/h.

---

## 13. Out of Scope (for v1)

Documented to prevent scope creep:

- **External archiving.** No SharePoint, no S3, no cloud uploader. The trimmed file lands in `OUTPUT_DIR`; downstream archival is somebody else's job.
- **Notification fan-out.** No email, no Teams. Status is observable via the admin UI and the `jobs` table.
- Transcript generation (use Zoom's built-in or add Whisper later).
- Filler word removal ("um", "uh") — requires transcript-driven editing; Phase 2.
- Automatic chaptering or highlight reel.
- Mobile UI. Four desktop users; mobile optimisation deferred.
- Localization of UI. English only for v1.

---

## 14. Conventions

- **Code style.** Black + Ruff. Line length 100. Type hints required on public functions; `mypy --strict` on `app/` excluding `app/ui/templates`.
- **Commits.** Conventional Commits (`feat:`, `fix:`, `chore:`, etc.). PRs squash-merge.
- **Branches.** `main` is always deployable. Feature branches `feat/<ticket>-<slug>`.
- **Tickets.** Linked in commit body and PR description.
- **Documentation.** Any change touching auth, logging, or external integrations updates this CLAUDE.md in the same PR.
- **Reviews.** Two reviewers for security-sensitive changes (auth, secrets, RBAC, audit log). One reviewer otherwise. Krishna's review required for any change to the trim pipeline.

---

## 14b. Admin UI surface (post-initial-commit)

| Page | Path | Notes |
|---|---|---|
| Jobs list | `/admin/jobs` | Table with status badges, trim-ratio bars, HTMX auto-refresh every 5s, summary tiles. |
| Job detail | `/admin/jobs/{id}` | Inline `<video>` players for original + trimmed (Range-supported), download buttons, "Direct URLs for this job" panel listing all five working endpoints with availability state, error panel with stack trace when failed, identifiers section (recording UUID, correlation ID, paths, sizes). HTMX auto-refresh every 5s while non-terminal. |
| Logs | `/admin/logs` | Live tail of every structured log line published by app + worker. Backed by a Redis stream `logs:stream` (capped at 10,000 entries via XADD MAXLEN). Level filter (debug/info/warning/error/critical), substring search, click correlation_id to filter to one job's events. Refreshes every 3s. |
| Docker reference | `/admin/docker` | Static page: every `docker compose` command an operator needs (lifecycle, logs, psql, Redis, queue management, volume inspection, shell access), plus a collapsible "common failure modes" accordion and a "where things live" persistence map. Each command has a copy button. |

**Direct endpoints (not under `/admin/`)**:
- `GET /jobs/{id}` — JSON status
- `GET /jobs/{id}/download` — trimmed MP4 (attachment); accept `?inline=true` for in-browser playback
- `GET /jobs/{id}/download/original` — un-trimmed source (downloadable from the moment download stage finishes, even if trim failed); same `?inline=true`

**Original preservation**. The download stage records `original_path` and `original_bytes` on the job row. Finalize moves both files into `OUTPUT_DIR` with a stable naming convention:
```
{YYYY-MM-DD}_{meeting_id}_{recording_uuid_tail}.original.mp4
{YYYY-MM-DD}_{meeting_id}_{recording_uuid_tail}.trimmed.mp4
```
This roughly doubles per-job storage; an explicit "delete original" button is a v1.5 follow-up.

**CSP note**. The admin templates currently load Tailwind via the Play CDN (`cdn.tailwindcss.com`) and Inter + JetBrains Mono from Google Fonts. Production deploy must compile a static Tailwind bundle and self-host the fonts to satisfy the strict CSP from §7.3 — tracked as a v1.5 task.

---

## 15. Open Decisions

These need resolving before code freeze; they're not blockers for v1 development to start:

1. **`OUTPUT_DIR` retention policy** — current default is "keep indefinitely." Decide whether a periodic cleanup (90/180-day) is wanted before the volume fills.
2. **Output filename convention** — current default `{YYYY-MM-DD}_{meeting_id}_{recording_uuid_tail}.mp4`. Switch to a slug-of-topic if downstream consumers prefer human-readable names.
3. **Trigger cadence** — who calls `/jobs/fetch`, how often, and for what range? Default proposal: nightly at 03:00 GST for `[yesterday, yesterday]`.
4. **Retry policy for terminal failures** — automatic vs manual? Current default: 2 automatic retries inside the worker, then manual.

---

*Last updated: 2026-04-28 (post first end-to-end run; added §14b for admin UI + original-file preservation). Owner: Krishna Pallapolu. Review cadence: monthly or on any architectural change.*

*See [REINFORCEMENT.md](./REINFORCEMENT.md) for the running log of issues hit during the first run and how each was fixed.*
