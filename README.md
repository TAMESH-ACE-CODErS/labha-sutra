# Labha Sutra

**Stop lead leakage. Recover revenue that is already yours.**

Labha Sutra is a lead-leakage & follow-up automation engine by **[Erster Mond](https://erster-mond.vercel.app/)**. It helps Indian SMBs and growth teams import messy lead sheets, follow up safely across WhatsApp/Email/SMS, and measure the rupee value of leads that were never contacted or never nudged.

> Built for real operations: dry-run first, human lock always, no duplicate sends.

## What it solves

- Leads sitting in Excel/Sheets with no follow-up.
- Same lead messaged twice because of number format differences.
- No visibility into *how much money* is leaking from uncontacted or silent leads.
- Automation that keeps messaging even after a human takes over.

## Core features (v1)

- **Dynamic CSV/XLSX import** — no fixed schema; your columns become template variables.
- **Template engine** — `[Name]` placeholders, fallbacks (`{"Name":"there"}`), and `{Hi|Hello}` spintax.
- **Fuzzy duplicate merge** — normalizes `9876543210`, `+91 98765 43210`, `09876543210`.
- **Dry-run by default** — preview/send simulation before any real dispatch.
- **Idempotent sends** — idempotency keys prevent double-sends.
- **Human lock + status colors** — `RED` / `YELLOW` / `GREEN` and a hard lock that stops automation.
- **Quiet hours (IST)** — blocks real sends outside configured hours (default 21:30–09:30 IST).
- **Suppression/opt-out handling** — reply webhook detects STOP/not-interested and suppresses future sends.
- **Lead leakage report** — uncontacted + inactive-no-reply leads, estimated leakage value in INR.
- **1-click AI diagnostic export** — Markdown report ready to paste into ChatGPT/Gemini/Claude.
- **Premium web UI** — landing page + dashboard.
- **Swappable channel adapters** — WhatsApp (WAHA-compatible), Gmail SMTP, SMS stub (DLT provider ready).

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

## Quickstart (Linux/macOS)

```bash
cp .env.example .env
chmod +x run.sh
./run.sh
```

## API endpoints (core)

| Method | Endpoint | Auth | Purpose |
|---|---|---:|---|
| GET | `/health` | no | Service health |
| GET | `/tenants` | no | List tenants |
| POST | `/tenants` | X-API-Key | Create tenant |
| POST | `/campaigns` | X-API-Key | Create campaign |
| GET | `/campaigns` | no | List campaigns |
| POST | `/templates` | X-API-Key | Create template |
| POST | `/templates/preview` | no | Render 3-row preview |
| POST | `/campaigns/{id}/leads/import` | X-API-Key | Import CSV/XLSX (deduped) |
| GET | `/campaigns/{id}/leads` | no | List leads |
| POST | `/campaigns/{id}/send` | X-API-Key | Dry-run / confirmed send |
| PATCH | `/leads/{lead_uid}/lock` | X-API-Key | Human lock / status |
| POST | `/webhooks/reply` | no* | Record reply + intent |
| POST | `/suppression` | X-API-Key | Add opt-out |
| GET | `/campaigns/{id}/leakage-report` | no | Leakage JSON/Markdown |
| GET | `/campaigns/{id}/events` | no | Recent events |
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

- `ADMIN_API_KEY` — required for mutating endpoints.
- `DATABASE_URL` — default SQLite (`sqlite+aiosqlite:///./labha_sutra.db`).
- `DRY_RUN_DEFAULT=true` — keep safe by default.
- `GMAIL_SMTP_*` — for real email sending.
- `WAHA_BASE_URL` / `WAHA_API_KEY` — for WhatsApp via WAHA.

## Project structure

```text
apps/
  api/                # FastAPI engine
    app/
      adapters/       # whatsapp / gmail smtp / sms stub
      services/       # parser, dedup, dispatcher, leakage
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
