# Labha Sutra

**Stop lead leakage. Recover revenue that is already yours.**

Labha Sutra is a lead-leakage & follow-up automation engine by **[Erster Mond](https://erster-mond.vercel.app/)**. It helps Indian SMBs and growth teams import messy lead sheets, follow up safely across WhatsApp and Email (with manual-assist Instagram/LinkedIn/Call queue), and measure the rupee value of leads that were never contacted or never nudged.

> Built for real operations: dry-run first, human lock always, no duplicate sends, **zero silent failures**.

## Honest delivery status (read this first)

`/dashboard` Step 1 reads `/health` live and shows the real gateway state:

- `WHATSAPP: MOCK / DRY_RUN` (amber) — *"No real WhatsApp gateway connected — messages will NOT arrive on phones"*
- `WHATSAPP: LIVE (WAHA / Evolution / Cloud API)` (green) — only when the gateway is reachable **and** linked/logged in
- `EMAIL: SMTP READY` or `EMAIL: MOCK`

A `Dry Run (Simulate Only)` is always a simulation (`DRY_RUN` event). `Send Live` on a MOCK gateway is logged as `MOCK_SENT` / `FAILED`, never as `SENT`. Every row records its exact `event_type` (`DRY_RUN`, `MOCK_SENT`, `SENT`, `DELIVERED`, `INVALID_PHONE`, `NOT_ON_WHATSAPP`, `GATEWAY_ERROR`, `FAILED`) plus `error_reason` in SQLite `events.payload_json`. Indian mobiles are strictly validated (`+91` + 10 digits starting 6–9); invalid numbers are logged as `INVALID_PHONE` and counted as validation leaks — never silently skipped or marked sent.

The **Unreached / Failed Send Leaks** counter in Step 4 sums `failed_count + invalid_phone_count + not_on_whatsapp_count` from `GET /campaigns/{id}/leakage-report`.

## What it solves

- Leads sitting in Excel/Sheets with no follow-up.
- Same lead messaged twice because of number format differences.
- No visibility into *how much money* is leaking from uncontacted or silent leads.
- Automation that keeps messaging even after a human takes over.

## Core features (v1)

- **4-step checkbox roadmap** — Intro & System Status → Templates → Campaigns & Leads → Automation, Live Tracking & Analysis; steps auto-check as real evidence appears.
- **Randomized X?Y send pacing** ? configurable Email/WhatsApp min/max delays, persisted at runtime, with preflight duration estimate and live countdown.
- **Template rotation + demo/competitor registry** ? single/random/weighted/sequence rotation and per-niche demo alternation with competitor angles (`data/businesses_and_demos.json`).
- **Multi-channel outreach queue** ? one opening line per lead; Email/WhatsApp automated (capped/paced), Instagram/LinkedIn/Call manual-assist; STOP/reply halts remaining touches.
- **Dynamic CSV/XLSX/XLS / Google Sheet import + quick single lead** — no fixed schema; your columns become `[Name]`, `[A]`/`[A1]` (`[AX]`) variables, with `[AX]` live 1-row preview.
- **Strict Indian phone validation** — strips `+91`, spaces, hyphens, leading `0`; requires 10 digits starting 6–9; invalid numbers logged as `INVALID_PHONE`.
- **Pre-Flight Validation Summary** — `Valid Mobile (+91 10-digit)` | `Invalid Format` | `Duplicate` | `Suppressed`.
- **Template engine** — `[Name]`, `[AX]` column placeholders, fallbacks (`{"Name":"there"}`), and `{Hi|Hello}` spintax.
- **Dry-run by default** — preview/send simulation before any real dispatch; explicit MOCK/LIVE gateway banner and failure reasons.
- **Idempotent sends** — idempotency keys prevent double-sends.
- **Human lock + status colors** — `RED` / `YELLOW` / `GREEN` and a hard lock that stops automation.
- **Quiet hours (IST)** — blocks real sends outside configured hours (default 21:30–09:30 IST).
- **Suppression/opt-out handling** — reply webhook detects STOP/not-interested and suppresses future sends.
- **Lead leakage report** — uncontacted + inactive-no-reply leads, estimated leakage value in INR.
- **1-click AI diagnostic export** — Markdown report ready to paste into ChatGPT/Gemini/Claude.
- **Premium web UI** — landing page + dashboard.
- **Swappable channel adapters** ? WhatsApp (WAHA / Evolution / Meta Cloud API) and Email (Gmail SMTP / Resend). SMS is not supported.

## Architecture

```text
┌──────────────────────────────┐        ┌──────────────────────────────┐
│  Premium Web UI (static)     │        │  Google Sheets + Apps Script  │
│  Landing + Dashboard         │        │  (live ops / human lock)      │
└──────────────┬───────────────┘        └──────────────┬───────────────┘
               │  REST (FastAPI)                       │ webhook (lock)
               └──────────────┬────────────────────────┘
                              ▼
                 ┌──────────────────────────┐
                 │  FastAPI Engine          │
                 │  - import/dedup          │
                 │  - templates/preview     │
                 │  - dispatcher (dry-run)  │
                 │  - leakage report        │
                 └─────┬──────────┬─────────┘
                       │          │
           ┌───────────▼──┐   ┌───▼───────────┐
           │ SQLite (WAL) │   │  Adapters      │
           │ tenants      │   │  WhatsApp/WAHA │
           │ campaigns    │   │  Gmail SMTP    │
           │ leads/events │   │  SMS (stub)    │
           └──────────────┘   └───────────────┘
```

## Quickstart (Windows)

```powershell
# 1) clone
git clone <your-repo-url>
cd labha-sutra

# 2) configure
copy .env.example .env
# edit .env (set ADMIN_API_KEY; optional SMTP/WAHA)

# 3) run (one command)
./run.bat
```

Then open:
- Web UI: http://localhost:8000/
- Dashboard: http://localhost:8000/dashboard
- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/health

## Portable Windows setup

Copy the whole `labha-sutra` folder (including `LabhaSutraSetup.exe` and `installer/setup_cli.py`) to a Windows PC and double-click `LabhaSutraSetup.exe`. The installer checks for Python 3.11+, creates `.venv`, installs `apps/api/requirements.txt`, copies `.env.example` to `.env` only when `.env` is missing, and offers to launch Labha Sutra. If Windows Defender flags the unsigned executable, run `setup.bat` instead. Use `LabhaSutraSetup.exe --check-only` to verify the local setup without installing, copying files, or launching the app.

## Quickstart (Linux/macOS)

```bash
cp .env.example .env
chmod +x run.sh
./run.sh
```

## Quick Start (Docker + Backend + Frontend)

One command starts WAHA (Docker), the FastAPI backend, and the dashboard frontend (served by the backend):

```powershell
.\run.bat
```

```bash
chmod +x run.sh
./run.sh
```

What it does:
- Creates/uses `.venv`, installs deps only when `uvicorn` is missing, creates `.env` from `.env.example` if needed.
- If Docker is running: `docker compose up -d waha`, then polls `http://127.0.0.1:3000` for WAHA readiness (~20s).
- If Docker is missing/stopped: prints one `[WARN]` and continues in **MOCK mode** (no abort).
- Starts backend + dashboard on `http://127.0.0.1:8000` and opens the dashboard after `/health` returns 200.

URLs:
- Dashboard (Frontend): `http://127.0.0.1:8000/dashboard`
- API Docs: `http://127.0.0.1:8000/docs`
- Health Check: `http://127.0.0.1:8000/health`
- WAHA Gateway: `http://127.0.0.1:3000`

Manual fallback:

```powershell
docker compose up -d waha
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir apps\api --host 127.0.0.1 --port 8000 --reload
```

Stop WAHA (keeps `waha_sessions` volume and `labha_sutra.db*` untouched):

```powershell
.\stop.bat
# or
docker compose stop waha
```

## Connect a real WhatsApp gateway (3 steps)

Until you complete these steps the badge stays `WHATSAPP: MOCK / DRY_RUN` and **no message reaches a phone**.

### Option A — WAHA (free / open-source, self-hosted Docker)

1. Start WAHA with Docker (persists your linked WhatsApp session):

   ```bash
   docker run -d --name waha -p 3000:3000 \
     -e WHATSAPP_DEFAULT_ENGINE=WEBJS \
     -v waha_sessions:/app/sessions \
     --restart unless-stopped devlikeapro/waha-plus:latest
   ```

2. Scan the QR to link WhatsApp (open `http://localhost:3000`, or call `GET http://localhost:3000/api/sessions/default/qr` as PNG and scan with WhatsApp → Linked devices). Verify `GET http://localhost:3000/api/sessions` shows `"status": "WORKING"`.

3. Put these exact keys in `.env` (repo root) and restart `./run.bat` / `./run.sh`:

   ```env
   WHATSAPP_PROVIDER=waha
   WAHA_BASE_URL=http://localhost:3000
   WAHA_SESSION=default
   WAHA_API_KEY=
   WHATSAPP_CHECK_EXISTS=true
   ```

   `/health` and Step 1 now show `WHATSAPP: LIVE (WAHA)`. `Send Live` uses WAHA `/api/sendText` and checks registration via `/api/contacts/check-exists` (`NOT_ON_WHATSAPP` when the number is not on WhatsApp).

### Option B — Meta WhatsApp Cloud API (official, free tier available)

1. Create a Meta app + WhatsApp product in [Meta for Developers](https://developers.facebook.com/), add a test/sending phone number, and get a permanent System User token.
2. Note the **Phone Number ID** and **Access Token**; verify `GET https://graph.facebook.com/v20.0/{PHONE_NUMBER_ID}` returns 200.
3. Put these exact keys in `.env` and restart:

   ```env
   WHATSAPP_PROVIDER=cloud_api
   META_WHATSAPP_PHONE_NUMBER_ID=your_phone_number_id
   META_WHATSAPP_TOKEN=your_permanent_token
   WHATSAPP_CHECK_EXISTS=true
   ```

   `/health` now shows `WHATSAPP: LIVE (Meta WhatsApp Cloud API)`. Cloud API has no public existence endpoint, so delivery errors are logged explicitly as `FAILED` / `GATEWAY_ERROR`.

### Option C — Evolution API (open-source Docker)

```env
WHATSAPP_PROVIDER=evolution
EVOLUTION_BASE_URL=http://localhost:8080
EVOLUTION_API_KEY=your_api_key
EVOLUTION_INSTANCE=default
WHATSAPP_CHECK_EXISTS=true
```

Email: set `GMAIL_SMTP_USER` and `GMAIL_SMTP_PASSWORD` (Gmail App Password) to flip `EMAIL: MOCK` -> `EMAIL: SMTP READY`, or set `EMAIL_PROVIDER=resend` + `RESEND_API_KEY` + `RESEND_FROM_EMAIL` for a verified custom-domain sender.

## API endpoints (core)

| Method | Endpoint | Auth | Purpose |
|---|---|---:|---|
| GET | `/health` | no | Service + gateway mode (`WHATSAPP: MOCK/LIVE`, `EMAIL: MOCK/SMTP READY/RESEND READY`) + safe-sending policy |
| GET | `/favicon.ico`, `/moon.svg` | no | Monochrome rotating moon SVG (200) |
| GET | `/tenants` | no | List tenants |
| POST | `/tenants` | X-API-Key | Create tenant |
| POST | `/campaigns` | X-API-Key | Create campaign |
| GET | `/campaigns` | no | List campaigns |
| POST | `/templates` | X-API-Key | Create template |
| POST | `/templates/preview` | no | Render 1-row / 3-row preview with `[AX]` placeholders |
| POST | `/campaigns/{id}/leads/import` | X-API-Key | Import CSV/XLSX/XLS (deduped, strict `+91` validation) |
| POST | `/campaigns/{id}/leads/from-sheet` | X-API-Key | Import public Google Sheet URL |
| POST | `/campaigns/{id}/leads/single` | X-API-Key | Quick single lead (Name, Phone, Email, Objective) |
| GET | `/campaigns/{id}/preflight` | no | Validation summary: valid / invalid / duplicate / suppressed |
| GET | `/campaigns/{id}/tracking` | no | Per-lead color-coded status + explicit `error_reason` |
| GET | `/campaigns/{id}/leads` | no | List leads |
| POST | `/campaigns/{id}/send` | X-API-Key | Dry-run / confirmed send (exact event types, no silent skips, randomized pacing) |
| GET | `/sending/intervals` | no | Active Email/WhatsApp X?Y send intervals + presets |
| POST | `/sending/intervals` | X-API-Key | Persist runtime send intervals (validated) |
| GET | `/campaigns/{id}/outreach-queue` | no | Multi-channel outreach queue (ready drafts per lead) |
| GET | `/demos/registry` | no | Demo/competitor registry (JSON) |
| PATCH | `/leads/{lead_uid}/lock` | X-API-Key | Human lock / status |
| POST | `/webhooks/reply` | no* | Record reply + intent |
| POST | `/webhooks/delivery` | X-API-Key | Record `DELIVERED` / `FAILED` / `NOT_ON_WHATSAPP` callback |
| POST | `/suppression` | X-API-Key | Add opt-out |
| GET | `/campaigns/{id}/leakage-report` | no | Leakage JSON/Markdown + `Unreached / Failed Send Leaks` |
| GET | `/campaigns/{id}/events` | no | Recent events |
| GET | `/api/admin/session` | no | Local loopback / signed-device access status (no PIN prompt) |
| GET | `/api/admin/hub` | local/device or X-API-Key | 3-section internal hub |
| POST | `/api/pricing/estimate` | no | Dual pricing estimator |
| GET | `/t/{lead_uid}/{link_id}?url=...` | no | Click tracking redirect |

\* protect with a shared secret in production.

## Google Sheets + Apps Script setup

1. Create a Google Sheet with lead columns (any names) and a `lead_uid` column.
2. Add columns: `status_color` (NONE/RED/YELLOW/GREEN), `human_lock` (TRUE/FALSE), `notes`.
3. Open **Extensions → Apps Script** and paste `apps_script/Code.gs`.
4. Set `LABHA_API_BASE` and `LABHA_API_KEY` in the script.
5. Use the **Labha Sutra** menu to sync status colors and push human-lock changes to the API.

The Apps Script is a lightweight glue layer — the FastAPI engine remains the source of truth.

## Safety defaults (important)

- Real sending is blocked unless `dry_run=false` AND `confirm=true`.
- Quiet hours block real sends (IST) unless `force=true`.
- `human_lock=true` or `RED` leads are never auto-messaged.
- Idempotency key prevents duplicate sends for the same lead/campaign/template/day.
- Opt-out replies (`STOP`, `not interested`, `band karo`, etc.) suppress future sends.

## Environment variables

See `.env.example`. Key ones:

- `ADMIN_API_KEY` — required for mutating endpoints from non-local callers/scripts (`X-API-Key`); the local `127.0.0.1` dashboard opens directly with no PIN.
- `SESSION_SECRET` — signing secret for the optional signed device cookie (the old `ADMIN_PIN` access-code feature is removed).
- `DATABASE_URL` — default SQLite (`sqlite+aiosqlite:///./labha_sutra.db`).
- `DRY_RUN_DEFAULT=true` — keep safe by default.
- `WHATSAPP_PROVIDER=waha|evolution|cloud_api`, `WHATSAPP_CHECK_EXISTS=true`.
- `WAHA_BASE_URL`, `WAHA_SESSION`, `WAHA_API_KEY` — WhatsApp via WAHA.
- `EVOLUTION_BASE_URL`, `EVOLUTION_API_KEY`, `EVOLUTION_INSTANCE` — WhatsApp via Evolution API.
- `META_WHATSAPP_PHONE_NUMBER_ID`, `META_WHATSAPP_TOKEN` — WhatsApp via Meta Cloud API.
- `GMAIL_SMTP_HOST`, `GMAIL_SMTP_PORT`, `GMAIL_SMTP_USER`, `GMAIL_SMTP_PASSWORD`, `GMAIL_FROM_NAME` — real email sending.
- `EMAIL_PROVIDER=gmail_smtp|resend`, `RESEND_API_KEY`, `RESEND_FROM_EMAIL` ? email provider toggle (unconfigured Resend falls back to MOCK, never crashes).
- `EMAIL_MIN_DELAY_SEC`, `EMAIL_MAX_DELAY_SEC`, `WHATSAPP_MIN_DELAY_SEC`, `WHATSAPP_MAX_DELAY_SEC` ? randomized X?Y pacing between live sends (runtime-editable in dashboard; defaults 30?90s email, 45?120s WhatsApp).
- `TEST_CONTACT_1_NAME/ PHONE`, `TEST_CONTACT_2_NAME/ PHONE` — approved test automation allowlist.

## Project structure

```text
apps/
  api/                # FastAPI engine
    app/
      adapters/       # whatsapp (waha/evolution/cloud) / email (smtp/resend)
          services/       # parser, dedup, dispatcher, leakage, rotation, demo registry, pacing
      main.py         # API routes
  web/                # premium landing + dashboard (static)
apps_script/Code.gs   # Google Sheets glue
docs/                 # notes
run.bat               # Windows one-command launcher
run.sh                # Linux/macOS launcher
```

## Sales templates (ready-to-use)

**Cold follow-up (WhatsApp)**
> Hi [Name], quick note from Erster Mond. We noticed you enquired about [Offer] earlier. Want a 5-min call this week? Reply YES and I’ll share slots.

**No-reply nudge (Email)**
> Subject: Quick follow-up on [Offer]  
> Hi [Name], just checking if this is still relevant. If not, reply “STOP” and I’ll close this loop.

**Booking CTA**
> Hi [Name], we can help with [Offer]. Pick a slot here: [Link]. If you’d like details first, reply “INFO”.

## Rotation, demos & sending intervals (current)

- **Template rotation modes**: `single`, `random`, `weighted` (weight % per channel ? niche, must total 100%), and `sequence` (step advances by prior live `SENT` count). Pool membership is based on the send channel + niche; inactive/trashed templates are excluded.
- **Demo/competitor registry**: `data/businesses_and_demos.json` (editable JSON; also Excel import/export via `/demos/registry*`). Demos are alternated per niche per lead; competitor angle is selected by niche/city (Gemini pick when available, deterministic fallback otherwise). Template variables: `[DEMO_URL]`, `[DEMO_NAME]`, `[DEMO_HIGHLIGHT]`, `[COMPETITOR_NAME]`, `[COMPETITOR_EDGE]`, `[COMPETITOR_SUMMARY]`. An imported per-lead `Demo_URL` wins over registry alternation.
- **Randomized send intervals (X?Y sec)**: live Email/WhatsApp sends wait a fresh random delay between consecutive messages (never fixed, never burst). Defaults: Email `30?90s`, WhatsApp `45?120s`. Configurable in Step 4 (persisted in SQLite settings, no restart) and enforced by the dispatcher; preview/preflight show the active interval and estimated batch duration.

## Roadmap (next)

- Lead scoring + decay prediction
- Multi-step sequences with wait/branch
- Official WhatsApp Business API provider
- DLT SMS provider integration
- Team roles, assignments, SLA escalations
- Calendar slot booking + reminders
- Postgres + Redis queue for high scale

## Built by Erster Mond

- Website: https://erster-mond.vercel.app/
- Contact: hello.erstermond@gmail.com

*Labha Sutra — because missed follow-ups are missed revenue.*
