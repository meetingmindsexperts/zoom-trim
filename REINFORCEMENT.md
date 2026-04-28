# Reinforcement Doc — Errors faced & fixes that landed

> Running log of issues hit during the first end-to-end run of the Zoom Trim pipeline, the root cause for each, and the change that fixed it. Ordered by where in the pipeline the failure showed up. Use this when reviewing similar code or onboarding a new engineer — every entry exists because the obvious answer was wrong, the docs were silent, or the fix was non-local.

Date: 2026-04-28
Author: Krishna (with Claude Code assist)
Codebase state: initial-commit + first-run patches → pushed as `meetingmindsexperts/zoom-trim`

---

## 1. Auth: dev bypass never activated, every page returned `{"error":"auth_error"}`

**Symptom.** Visiting `http://localhost:8080/admin/jobs` in dev mode (with empty `OIDC_*` env vars) returned `{"error":"auth_error"}` instead of the dev-bypass principal.

**Root cause.** [`app/config.py`](app/config.py) had:

```python
@property
def oidc_configured(self) -> bool:
    return self.oidc_client_id is not None and self.oidc_client_secret is not None
```

When `.env` declares `OIDC_CLIENT_ID=` (empty), pydantic's `SecretStr` loads it as `SecretStr("")` — **not** `None`. So `is not None` was always `True`, `oidc_configured` reported `True`, `dev_auth_bypass` reported `False`, and the `current_principal` dependency raised `AuthError`.

**Fix.** Treat empty SecretStr as unconfigured.

```python
@property
def oidc_configured(self) -> bool:
    cid = self.oidc_client_id.get_secret_value() if self.oidc_client_id else ""
    csec = self.oidc_client_secret.get_secret_value() if self.oidc_client_secret else ""
    return bool(cid) and bool(csec)
```

**Generalization.** Anywhere we test `SecretStr is None`, also check the underlying string is non-empty. This is a class of bug that bites whenever a config option is "optional" but defined in the schema.

---

## 2. Zoom returns `400 Bad Request` on `/meetings/{id}/recordings`

**Symptom.** Worker successfully listed recordings, then crashed when trying to fetch a fresh download URL:

```
GET /v2/meetings/82853833382/recordings → 400 Bad Request
```

**Root cause.** Zoom's `/meetings/{meetingId}/recordings` endpoint accepts both numeric meeting IDs and meeting UUIDs, but the **numeric ID only resolves the live/most-recent instance**. For a past meeting that's already been recorded, you must use the meeting's UUID, and the UUID must be URL-encoded (and double-encoded if it begins with `/` or contains `//` — Zoom API quirk).

This is documented in CLAUDE.md §17 ("Zoom UUIDs can contain `/` and `==`. URL-encode them when used in API paths.") but the original code passed the numeric ID anyway.

**Fix.** [`app/integrations/zoom.py`](app/integrations/zoom.py): added `_encode_meeting_path()` helper, renamed parameter to `meeting_uuid`, applied single-encode by default and double-encode when needed. [`app/workers/download.py`](app/workers/download.py): pulled `meeting_uuid` from `source_event` instead of using `job.meeting_id`.

```python
def _encode_meeting_path(meeting_identifier: str) -> str:
    once = urllib.parse.quote(meeting_identifier, safe="")
    needs_double = meeting_identifier.startswith("/") or "//" in meeting_identifier
    return urllib.parse.quote(once, safe="") if needs_double else once
```

**Generalization.** Any Zoom API path that accepts "meeting ID or UUID" should default to UUID for past meetings. A numeric meeting ID in this codebase should be treated as a display value, not a join key.

---

## 3. ⚠️ OAuth access token leaked into worker stdout

**Symptom.** When a download URL returned 404 (because the user deleted the test recordings on Zoom's side), the worker stack trace printed:

```
SourceGoneError: https://us06web.zoom.us/rec/download/...?access_token=eyJ...
```

The access_token was a full Zoom S2S OAuth bearer.

**Root cause.** Two layers, both leaking:

1. `download.py` passed the full URL into the exception: `raise SourceGoneError(url)`. The URL contained `?access_token=<bearer>` because we'd appended it for Zoom's CDN.
2. `httpx` and `httpcore` log every request at INFO level via stdlib `logging`, including the full URL. Even if our code never logged the URL, httpx did.

**Fix.**

1. Added `_scrub_url()` in `download.py` that strips the query string and any token-like path segments before raising:

   ```python
   def _scrub_url(url: str) -> str:
       host_path, _, _ = url.partition("?")
       parts = host_path.split("/")
       return "/".join(parts[:5]) + ("/<token>" if len(parts) > 5 else "")
   ```

2. Promoted httpx/httpcore loggers to WARNING in `logging_config.py`:

   ```python
   for noisy in ("httpx", "httpcore", "httpx._client"):
       logging.getLogger(noisy).setLevel(logging.WARNING)
   ```

**Generalization.** Token leakage isn't only about *our* log lines — any third-party library that logs URLs or headers can leak. Audit at integration-time, not just when reviewing your own code. Our `LOGGING_REDACT_KEYS` set in structlog only redacts structured fields; it cannot scrub arbitrary text inside an exception message. The defensive line is "never put a secret into a value that downstream code might convert to `str()`."

**Followup.** Tokens are 1-hour S2S OAuth bearers, so the operational blast radius is small. The `client_secret` was never exposed (only the derived bearer). No rotation required, but the leak is a reminder that bearer-in-URL is fragile.

---

## 4. `auto-editor` crashed at import: `ModuleNotFoundError: No module named 'numpy'`

**Symptom.** `auto-editor --version` errored out before printing anything. Trim stage failed for every job with `trim_tool_error`.

**Root cause.** The Dockerfile installs auto-editor with `--no-deps`, intentionally — auto-editor's PyPI metadata declares a `pyav` dependency that doesn't exist on PyPI (the real package is `av`). The `--no-deps` flag avoids that resolution failure. But it also skipped numpy, which **is** a real, installable transitive dep that auto-editor imports at startup (`from numpy import float64`).

**Fix.** Added explicit numpy install in [`Dockerfile`](Dockerfile):

```dockerfile
RUN pip install -r requirements.lock \
 && pip install --no-deps auto-editor==25.3.1 \
 && pip install "numpy==2.0.2"
```

**Generalization.** `--no-deps` is a sharp tool. Whenever you use it, you take ownership of every transitive dep the package would have pulled in. Inspect `pip show auto-editor` after install and compare against the package's declared deps; install whichever ones are real. The runbook `ops/runbooks/auto-editor-upgrade.md` should be the place this lives.

---

## 5. `auto-editor` crashed with `Unknown option: --silent-threshold`

**Symptom.** After fixing numpy, the next failure was:

```
Error! Unknown option: --silent-threshold
```

**Root cause.** auto-editor 25.x replaced the legacy `--silent-threshold 0.04` flag with the unified `--edit METHOD:param=value` syntax. Our default args still used the old form.

**Fix.** [`app/workers/trim.py`](app/workers/trim.py):

```python
DEFAULT_ARGS = ["--margin", "0.3sec", "--edit", "audio:threshold=0.04"]
```

**Generalization.** auto-editor is the kind of fast-moving CLI where flags rename or unify between minor versions. The bump-procedure described in `ops/runbooks/auto-editor-upgrade.md` should include an end-to-end run on a regression fixture, not just `--version`. Module-level constants like `DEFAULT_ARGS` should be the only place flags exist, so a migration is one edit.

---

## 6. Recording silently skipped: `MASH in Focus` not enqueued

**Symptom.** A real recording titled "MASH in Focus" (Apr 25, 2026, meeting `82111731606`) existed on Zoom but `app.cli fetch` returned `meetings: 1, files: 0` for that day. No job was created.

**Root cause.** The meeting was recorded as `shared_screen_with_gallery_view` (panel discussion format), but [`app/config.py`](app/config.py) only listed three preferred types:

```python
("shared_screen_with_speaker_view", "speaker_view", "shared_screen")
```

`_select_preferred_files()` returned `[]`, so the meeting contributed zero files to the fetch result and no job row was inserted. From the operator's POV, the recording just vanished.

**Fix.** Extended the preference list with gallery-view fallbacks:

```python
zoom_preferred_file_types: tuple[str, ...] = (
    "shared_screen_with_speaker_view",
    "speaker_view",
    "shared_screen",
    "shared_screen_with_gallery_view",
    "gallery_view",
)
```

The list is preference-ordered: speaker-view variants still win when present, gallery is the fallback only when nothing else exists.

**Generalization.** "Silent skip" is the most dangerous failure mode in an ingest pipeline because there's nothing in the UI or logs to tell the operator a recording exists. Future improvement: when a meeting has *any* MP4 file but none match the preference list, log a WARN with the available types so the operator can decide whether to add to the fallback list. Tracking issue: add `skipped_no_preferred_type` counter to the fetch result.

---

## 7. `RedisError: 'SecretStr' object has no attribute 'startswith'`

**Symptom.** A small one — when re-enqueueing jobs from a one-off Python REPL, `Redis.from_url(settings.redis_url)` crashed because `redis_url` is a SecretStr.

**Root cause.** Pydantic v2 `SecretStr` doesn't auto-coerce to str. `Redis.from_url()` does `url.startswith("redis://")`, which is a string method.

**Fix.** Always unwrap explicitly: `Redis.from_url(settings.redis_url.get_secret_value())`. This matters anywhere we hand a SecretStr to a non-pydantic-aware library.

**Generalization.** When introducing a new SecretStr field, grep for every direct use and ensure it's unwrapped at the boundary. Consider a typed wrapper that overrides `__str__` to raise — that would have caught this at first call instead of at runtime in the body of a third-party library.

---

## 8. Worker restarts kill in-flight downloads (architectural, not a bug)

**Observation.** Every time we changed code in `app/` we restarted the worker container, which killed in-progress downloads. The DB row stayed in `downloading` state with no `scratch_path`; only the heartbeat sweeper would have eventually marked it `failed_orphaned`.

**Status.** This is by design — the worker has resumable downloads (Range header, 5 retries) so a crash is recoverable, but a full restart still loses progress for the currently-pulled chunk. We accepted this tradeoff for v1 because the throughput is low and operator-paced.

**Followup for v1.5.** Either (a) signal the worker with SIGTERM and let it finish the current job before exiting, or (b) checkpoint download offset to the DB row every N MB. Option (a) is simpler if RQ already does this — verify before implementing.

---

## 9. UI 1.0 was unstyled HTML

**Symptom.** The original templates rendered raw HTML with a single `app.css` that wasn't very designed. The user (rightly) asked for a proper UI.

**Fix.** Rebuilt `base.html`, `jobs_list.html`, `job_detail.html` with Tailwind via Play CDN (acceptable for dev; production should compile to a static file per CLAUDE.md §7.3 strict CSP). Added Inter for UI text and JetBrains Mono for IDs/correlation IDs. Status colors: blue=in-flight, indigo=trimming, violet=finalizing, emerald=succeeded, rose=failed. HTMX polling at 5s on the list view and detail view (only when not in a terminal state) so progress shows live without a refresh.

**Generalization.** Don't ship unstyled admin UIs even for "internal tools." A pipeline that operators actually want to use is one they can read at a glance. The cost of Tailwind via CDN + HTMX is essentially zero (no build step, no SPA), and the UX gain is large.

---

## 10. Ops feature added: `/admin/logs` page

**Why.** Once we had structured logs flowing through stdout, the only way to read them was `docker compose logs -f worker | jq`. The user asked for a UI surface.

**Implementation.**

- `logging_config.py`: new structlog processor `emit_to_stream` runs *after* `redact_secrets` and writes each event dict into a Redis stream `logs:stream` (capped at 10,000 entries via `XADD MAXLEN ~ 10000`).
- `api/admin.py`: new `/admin/logs` route that reads via `XREVRANGE`, filters by min level + substring, returns 200 entries.
- `templates/logs.html`: live tail with HTMX polling at 3s, level toggle pills (debug/info/warning/error/critical), search box, click-to-filter on correlation ID, color-coded left border per level.

**Why Redis Streams over a logs table.** Bounded by design (we never have to remember to GC), cross-process (worker and app both publish), no schema migration. The DB stays the source of truth for *jobs*, not transient events.

**What it does not do.** No persistence past 10k entries, no full-text search, no time-range query. For long-term log archive, the structured stdout still flows to whatever Docker logging driver / CloudWatch is configured.

---

## 11. Trim fallback chain — quiet recordings shouldn't block the pipeline

**Symptom.** A 5MB "Featured Session" clip kept failing with `entire_recording_silent` even though it had clearly *recorded something*. ffprobe showed audio at ~3 kbps — essentially noise floor.

**Root cause.** auto-editor's silence detection has a hard threshold; below it, the entire timeline is "silent" and the encode produces zero output. Different recordings need different thresholds. The CLAUDE.md §9.3 conservative-fallback prescription was correct but hadn't been implemented.

**Fix.** Three-tier fallback in [`app/workers/trim.py`](app/workers/trim.py):

1. **Primary** — `--margin 0.3sec --edit audio:threshold=0.04` (the documented default)
2. **Conservative** — on empty-timeline output, retry with `--margin 0.5sec --edit audio:threshold=0.001`. Catches anything above the actual noise floor.
3. **Pass-through** — if both fail, ffmpeg stream-copies the source to `.trimmed.mp4` (`-c copy`, no re-encode), records `trim_ratio=0`, marks `succeeded`. The operator gets a reviewable file; the UI's "0% shorter" stat communicates "we couldn't trim this."

**Side-fix.** Original `_run_auto_editor()` always pre-pended `DEFAULT_ARGS`, which meant the fallback retry duplicated `--margin`. auto-editor 25.x rejects duplicate flags. Restructured to pass full arg lists from the caller.

**Side-fix #2.** Added `NoVideoTrackError` for the case where Zoom labels a recording as a video type but ships an audio-only MP4 (presenter never enabled camera). ffprobe-checks the file before invoking auto-editor and surfaces the clearer error code.

**Generalization.** Any pipeline stage that filters or detects content needs an answer for "what if there's nothing to detect?" Three options, in order of operator preference: (a) succeed with a clearer signal that nothing happened (`trim_ratio=0`), (b) fail with a precise error code that tells them what to do next, (c) fail generically. We default to (a) when it's safe; (b) when it isn't.

---

## Patterns that emerged

A few themes show up across multiple bugs above:

1. **Empty-but-not-None traps.** Pydantic SecretStr loaded from `.env` keys that are present but blank confused `is None` checks. Same for empty strings vs. truthy checks. The defensive pattern is `bool(value)`, not `value is not None`, when "blank" is semantically equivalent to "missing."

2. **`--no-deps` makes you the dependency resolver.** Every transitive dep skipped by `--no-deps` becomes your responsibility. Pin them explicitly in the Dockerfile right next to the `--no-deps` line.

3. **CLIs change flags between minor versions; module-level constants insulate.** `DEFAULT_ARGS` exists in exactly one file. The cost of changing `--silent-threshold` to `--edit audio:threshold=...` was one line. If those flags had been inlined into a subprocess call somewhere deep, this would have been a search-and-replace migration.

4. **Tokens leak through libraries you don't own.** Auditing your own code is necessary but not sufficient. Any library that logs URLs or headers (httpx, requests, urllib, aiohttp) is a leak surface. Silence them at the logging-config layer, and never put a secret in a string that you don't fully control downstream of.

5. **"Skipped" is a failure mode.** Anything that filters in the data path — preference lists, status filters, file-type allowlists — should emit a counted log entry when it drops something. Silent skips are how operators lose recordings.

6. **API IDs vs. UUIDs are different join keys.** Whenever an external API has both, default to the UUID for reads of past state, and use the human-readable ID for display only.

---

*This document gets updated whenever a non-trivial issue is fixed. If you found this useful and just hit something painful, add it.*
