# Zoom Recording Trim Pipeline

Capture Zoom cloud recordings — live via `recording.completed` webhook **or** on demand by date range — run them through `auto-editor` to remove silence, and emit the trimmed videos to a local output directory. The admin UI exposes the processed videos for download. **No domain required for local dev** (use ngrok / Cloudflare Tunnel); no SSO, no cloud storage.

> **First time? Read [LOCAL_SETUP.md](./LOCAL_SETUP.md)** — a 10-minute, zero-ambiguity walkthrough that goes from a fresh checkout to a downloaded trimmed video.

For the full spec see [CLAUDE.md](./CLAUDE.md) and for a guided tour of the codebase patterns + dependencies, open [PYTHON_EXPLAINER.html](./PYTHON_EXPLAINER.html) in a browser.

## Quickstart (after reading LOCAL_SETUP.md)

```bash
cp .env.example .env                                    # paste 3 Zoom S2S values
docker compose up -d postgres redis
docker compose run --rm app alembic upgrade head
docker compose up
```

App on `:8080`. The admin UI is at <http://localhost:8080/admin/jobs> and auto-logs in as a dev user (no SSO needed in development).

### Admin pages

| Page | URL |
|---|---|
| Jobs (live, auto-refreshing) | <http://localhost:8080/admin/jobs> |
| Job detail (inline original + trimmed players) | `/admin/jobs/{id}` |
| Logs (live tail, level filter, correlation search) | <http://localhost:8080/admin/logs> |
| Docker reference (commands + troubleshooting) | <http://localhost:8080/admin/docker> |

### Direct video URLs (no UI)

| Path | Purpose |
|---|---|
| `GET /jobs/{id}/download` | Trimmed MP4 (downloads as attachment) |
| `GET /jobs/{id}/download?inline=true` | Trimmed MP4 (browser playback) |
| `GET /jobs/{id}/download/original` | Un-trimmed source from Zoom (downloads) |
| `GET /jobs/{id}/download/original?inline=true` | Un-trimmed source (browser playback) |

## Trigger a fetch (CLI)

```bash
docker compose exec app python -m app.cli fetch \
  --from 2026-04-01 --to 2026-04-28 --user me
```

Output:

```json
{ "batch_id": "01HW…", "enqueued": 12, "skipped_duplicate": 3, "skipped_no_video": 0 }
```

Each enqueued recording becomes one job in the `jobs` table; the worker downloads → trims → places the result in `OUTPUT_DIR`. Re-running the same range is safe — duplicates are skipped via the `recording_uuid` UNIQUE constraint.

## Trigger a fetch (HTTP, for cron / scheduler)

```bash
TS=$(date +%s)
BODY='{"from_date":"2026-04-01","to_date":"2026-04-28"}'
SIG=$(printf "%s.%s" "$TS" "$BODY" | openssl dgst -sha256 -hmac "$TRIGGER_HMAC_SECRET" -hex | awk '{print $2}')

curl -X POST http://localhost:8080/jobs/fetch \
  -H "x-trigger-timestamp: $TS" \
  -H "x-trigger-signature: $SIG" \
  -H "content-type: application/json" \
  -d "$BODY"
```

## Job lifecycle

```
PENDING → DOWNLOADING → TRIMMING → FINALIZING → SUCCEEDED
                                              ↘
                                                FAILED
```

`GET /jobs/{id}` returns status; `GET /jobs/{id}/download` streams the trimmed MP4 once `SUCCEEDED`. The un-trimmed source is preserved under `original_path` from the moment the download stage completes — accessible at `GET /jobs/{id}/download/original` even when trim itself fails, so reviewers can inspect the raw Zoom file.

For a running log of issues hit during the first end-to-end run and how each was fixed, see [REINFORCEMENT.md](./REINFORCEMENT.md).

## Tests, lint, security

```bash
docker compose run --rm app pytest -v
docker compose run --rm app ruff check .
docker compose run --rm app mypy app/
docker compose run --rm app bandit -r app/
docker compose run --rm app pip-audit
```

## Layout

See [CLAUDE.md §4](./CLAUDE.md). In short: `app/` is the FastAPI service + RQ worker, `tests/` mirrors it, `ops/runbooks/` is the operator handbook.

## Owner

Krishna Pallapolu — Development Manager, Meeting Minds Group.
