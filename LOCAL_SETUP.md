# Local Setup — Zero-Ambiguity Walkthrough

> Goal: get the pipeline running on your laptop in ~15 minutes, hook up Zoom webhooks (so new recordings auto-process), AND keep the date-range fetch as a backfill safety net. **No domain. No SSO. No cloud storage.**

---

## TL;DR — answers to the obvious questions

| Question | Answer |
|---|---|
| Do I need a domain? | **No.** A free public tunnel (ngrok or Cloudflare) gives you an HTTPS URL pointing at your laptop. That's the URL you paste into Zoom. |
| Do I need SSO / Entra ID? | **No, in dev.** Leave the `OIDC_*` vars blank — admin UI auto-logs you in. |
| Do I need to sign HMAC headers when calling `/jobs/fetch` from curl? | **No, in dev.** Leave `TRIGGER_HMAC_SECRET=dev-no-auth`. |
| Are we using AWS S3 / SharePoint / any cloud? | **No.** Trimmed `.mp4` files land in a local Docker volume. |
| Webhooks vs date-range fetch? | **Both.** Webhooks fire when a recording finishes (live). `/jobs/fetch` is for backfill / recovery / catch-up. Same enqueue path → same worker. |
| Where exactly does the processed video go? | A Docker volume at `/var/lib/zoom-trim/output` inside the container. Bind-mount it to a host folder if you want files to appear on your Mac directly. |

---

## Prerequisites

1. **Docker Desktop** (or Docker Engine + compose plugin).
2. **A Zoom account** with admin rights to create a Server-to-Server OAuth app. A Zoom Pro account works.
3. A **public tunnel tool** — install one of:
   - [`ngrok`](https://ngrok.com/download) — free, requires email signup.
   - [`cloudflared`](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) — free, no signup needed for quick tunnels.

---

## Step 1 — Create the Zoom S2S OAuth app (~3 min)

1. Open <https://marketplace.zoom.us/develop/create>.
2. Pick **Build App → Server-to-Server OAuth → Create**.
3. Name it (e.g. `Local Trim Dev`).
4. **App Credentials tab** — copy these three values, you'll paste them into `.env`:
   - **Account ID**
   - **Client ID**
   - **Client Secret**
5. **Information tab** — fill in any required fields.
6. **Scopes tab** — add:
   - `cloud_recording:read:list_user_recordings:admin`
   - `cloud_recording:read:recording:admin`
   - `user:read:user:admin`
7. **Feature → Event Subscriptions tab**:
   - Toggle **Event Subscriptions** ON.
   - Click **+ Add Event Subscription**, name it `Local Trim Dev`.
   - **Event notification endpoint URL**: leave blank for now — we'll fill it in Step 4.
   - Add events: under **Recording**, tick `All Recordings have completed` (this is `recording.completed`).
   - Click **Save**.
   - Now you'll see a **Secret Token** field — **copy this**, it's separate from the Client Secret.
8. **Activation tab** — click **Activate your app**.

You now have **four** secrets to paste into `.env`: Account ID, Client ID, Client Secret, **and** the Webhook Secret Token.

---

## Step 2 — Configure `.env` (~1 min)

```bash
cd /path/to/video-edit
cp .env.example .env
```

Open `.env` and fill these four lines (paste from Step 1):

```ini
ZOOM_S2S_ACCOUNT_ID=<paste account id>
ZOOM_S2S_CLIENT_ID=<paste client id>
ZOOM_S2S_CLIENT_SECRET=<paste client secret>
ZOOM_WEBHOOK_SECRET_TOKEN=<paste secret token from Event Subscriptions tab>
```

Leave everything else at the defaults (the dev-mode bypass takes care of OIDC + HMAC for you).

---

## Step 3 — Start the stack (~2 min first run)

```bash
docker compose up -d postgres redis
docker compose run --rm app alembic upgrade head
docker compose up
```

You should see lines like:

```
app-1     | {"ts": "...", "msg": "app.startup", "version": "0.1.0", "env": "development"}
worker-1  | {"ts": "...", "msg": "worker.start", ...}
```

Sanity check:

```bash
curl http://localhost:8080/healthz       # → {"status":"ok"}
```

Browser → <http://localhost:8080/admin/jobs> — you're auto-logged in as `dev@localhost`. Empty list.

---

## Step 4 — ★ Get a public webhook URL ★

Zoom needs a public HTTPS URL to deliver webhooks to. You have two free options. Pick one:

### Option A — ngrok (easiest)

```bash
ngrok http 8080
```

Output:

```
Forwarding   https://abc-123-456.ngrok-free.app -> http://localhost:8080
```

**Your webhook URL is:** `https://abc-123-456.ngrok-free.app/webhooks/zoom`

### Option B — Cloudflare Tunnel (no signup)

```bash
cloudflared tunnel --url http://localhost:8080
```

Output:

```
+--------------------------------------------------------------------------------------------+
|  Your quick Tunnel has been created!                                                       |
|  https://random-words-here.trycloudflare.com                                               |
+--------------------------------------------------------------------------------------------+
```

**Your webhook URL is:** `https://random-words-here.trycloudflare.com/webhooks/zoom`

---

### Now go register that URL with Zoom:

1. Go back to your S2S app in Zoom Marketplace → **Feature → Event Subscriptions**.
2. Click your subscription (the one you created in Step 1.7).
3. Paste the URL from above into **Event notification endpoint URL**.
4. Click **Validate** — Zoom will POST a CRC challenge to your endpoint. The handler in `app/api/webhooks.py` responds within 3 seconds with the correct token. You should see a green "Validated" badge.
5. Click **Save**.

> **Heads-up about ngrok free / Cloudflare quick tunnels**
> Both regenerate the public hostname every time you restart them. After a restart, you'll need to update the URL in Zoom. Paid ngrok or a named Cloudflare tunnel keeps the URL stable.

---

## Step 5 — Test it end-to-end

Two ways to trigger a job:

### A. Wait for a Zoom recording to finish

Start a Zoom meeting, record to the cloud, end it. Within a minute or two, Zoom POSTs `recording.completed` to your tunnel. Watch the `app` container logs:

```
app-1   | {"msg": "webhook.zoom.enqueued", "job_id": "...", "recording_uuid": "...", "meeting_id": "..."}
worker-1| {"msg": "pipeline.complete", "job_id": "..."}
```

### B. Backfill an old recording via /jobs/fetch

Use the date-range API for anything that already exists in your account:

```bash
docker compose exec app python -m app.cli fetch \
    --from 2026-04-01 --to 2026-04-28 --user me
```

Both paths land in the same `jobs` table and run through the same worker pipeline.

---

## Step 6 — Find the processed video

Three options, pick whichever:

### Option 1 — Admin UI

<http://localhost:8080/admin/jobs> → click a `succeeded` job → **Download trimmed video**.

### Option 2 — API

```bash
curl -O http://localhost:8080/jobs/<job_uuid>/download
```

### Option 3 — Pull from the Docker volume

```bash
docker compose exec app ls -lh /var/lib/zoom-trim/output
docker compose cp app:/var/lib/zoom-trim/output/2026-04-28_123_xyz.mp4 ./trimmed.mp4
```

### Optional — bind-mount output to a host folder

Edit `docker-compose.yml`, in both the `app` and `worker` services replace the `output` volume entry:

```yaml
    volumes:
      - ./app:/app/app
      - scratch:/var/lib/zoom-trim/scratch
      - /Users/you/Movies/zoom-trimmed:/var/lib/zoom-trim/output    # ← bind mount
```

Re-run `docker compose up -d`. Trimmed files now appear in `~/Movies/zoom-trimmed/` directly.

---

## What's where (mental model)

```
                ┌─ Zoom Cloud
                │   │
                │  (1) recording.completed (live)
                │   │
                ▼   ▼
        ┌─────────────────┐    your laptop
        │  ngrok / cflare │ ◀──────────────── public HTTPS URL ─── Zoom
        │  tunnel (:8080) │                                          │
        └────────┬────────┘                                          │
                 │ forwards to                                       │
                 ▼                                                   │
   ┌──────────────────────────────────────────────┐                  │
   │ Docker compose                               │                  │
   │                                              │                  │
   │  ┌─────────┐  ┌─────────┐  ┌──────────────┐  │      ┌───────────▼────────┐
   │  │postgres │  │ redis   │  │ app  :8080   │◀─┼──────│ /webhooks/zoom     │
   │  │ jobs    │  │ queue   │  │ FastAPI      │  │      │ /jobs/fetch (CLI)  │
   │  └─────────┘  └────┬────┘  │ admin UI     │  │      │ /admin/jobs (UI)   │
   │       ▲            │       └──────┬───────┘  │      └────────────────────┘
   │       │            │              │ enqueue   │
   │       │            ▼              ▼          │
   │       │   ┌──────────────────────────────┐   │
   │       └───┤ worker  (RQ)                 │   │
   │           │  download → trim → finalize  │   │
   │           └──────────┬───────────────────┘   │
   │                      │                       │
   │      Volume "scratch" (transient)             │
   │      Volume "output"  /var/lib/zoom-trim/output ★ trimmed MP4s ★
   └──────────────────────────────────────────────┘
```

Nothing leaves your laptop except (a) requests to Zoom's API to download recordings and (b) the inbound webhook delivered through the tunnel. There's no S3, no SharePoint, no other cloud surface.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Zoom **Validate** button times out / fails | Tunnel isn't running, or ngrok/cloudflared restarted and your URL changed. | Re-run `ngrok http 8080`; copy the new URL into Zoom; click **Validate** again. |
| Validate fails with signature mismatch | `ZOOM_WEBHOOK_SECRET_TOKEN` in `.env` doesn't match the **Secret Token** shown in the Zoom Event Subscriptions tab. | Re-copy from Zoom Marketplace and restart `app` container. |
| Webhook arrives but nothing happens | `worker` container not running, or no MP4 in the `recording_files` array. | `docker compose ps` — make sure `worker` is up. Check container logs for the `webhook.zoom.*` lines. |
| `app` container crashes on startup with `validation error: zoom_s2s_*` | One of the three Zoom values is missing in `.env`. | Re-paste from Zoom Marketplace → App Credentials. |
| Job fails with `token_expired` | S2S app deactivated, or scopes changed. | Zoom Marketplace → your app → Activation → Activate. |
| Job fails with `insufficient_disk` | Docker has < 4× the recording size free. | Docker Desktop → Settings → Resources → bump disk image size. |
| `POST /jobs/fetch` returns 401 | `TRIGGER_HMAC_SECRET` is set to a real value (not `dev-no-auth`), and the request wasn't signed. | For local dev keep `TRIGGER_HMAC_SECRET=dev-no-auth`. |
| Admin UI keeps redirecting to login | `OIDC_CLIENT_ID` is set; the system thinks you want real OIDC. | Clear all `OIDC_*` lines in `.env` for the dev bypass. |

---

## When you're ready for production

The dev bypass (no OIDC, no HMAC) is *only* active when **all** of these are true:
- `APP_ENV=development`
- `OIDC_CLIENT_ID` is unset
- `TRIGGER_HMAC_SECRET=dev-no-auth`

The moment you set `APP_ENV=staging` or `production`, the app refuses to start unless you've configured real OIDC + HMAC. See `CLAUDE.md` §6, §7.1.

For prod, you'll also want a stable webhook URL — that means a real domain (e.g. `recordings.yourcompany.com`) pointing at the deployed instance, not a tunnel.

---

## Where to read next

- **`CLAUDE.md`** — full spec.
- **`PYTHON_EXPLAINER.html`** — guided tour of patterns, algorithms, dependencies.
- **`ops/runbooks/`** — incident response.
