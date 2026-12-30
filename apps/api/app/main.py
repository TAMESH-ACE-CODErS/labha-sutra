from __future__ import annotations
import io, csv, json, os, hmac, hashlib, time, re, mimetypes, uuid, asyncio, random
from pathlib import Path
from contextlib import asynccontextmanager
from typing import List, Dict, Any, Optional
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Header, Query, Request, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse, FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from .config import settings
from .database import init_db, get_db, SessionLocal
from .models import Tenant, Campaign, Template, Lead, Event, Suppression, Alert, InboundEvent, OutreachTouch, SendLog, DemoState, Tracker, TrackerEntry, TRACKER_STATUSES
from .services.parser import render_template, render_template_html, normalize_phone, normalize_email, phone_validation_reason, validate_country_phone, detect_intent, find_unresolved_template
from .services.dedup import dedupe_rows, preflight_validate, find_value, PHONE_KEYS, EMAIL_KEYS
from .services.dispatcher import dispatch_campaign, record_reply, CHANNEL_SENDERS, is_suppressed, is_quiet_hours
from .services.sending_policy import policy_payload, preflight_payload
from .services.runtime_settings import get_send_interval, get_all_send_intervals, set_send_interval, estimate_batch_duration_sec
from .adapters.email_smtp import test_smtp_connection as test_smtp_handshake
from .services.spam_lint import lint_template
from .adapters.whatsapp import gateway_status, check_whatsapp_exists, waha_session_status, waha_create_session, waha_get_qr, waha_stop_session, ensure_waha_webhook, waha_disconnect_session, waha_reset_and_qr
from .services.qualification import schedule_qualification
from .services.alerts import OPERATOR_NAMES, create_alert, maybe_delivery_failure_alert, run_operator_checks
from .services.excel_export import build_campaign_workbook
from .services.csv_export import build_campaign_csv
from .services.lead_filters import filter_leads, has_filters, lead_matches, parse_tags
from .services.outreach import (build_channel_messages, find_outreach_fields, generate_opening_lines,
                                outreach_stop_reason, schedule_opening_lines, stop_all_touches)
from .services.rotation import ROTATION_MODES, lead_niche, normalize_niche, pool_for_templates, pool_weight_totals, select_template
from .services import demo_registry as demo_registry_svc
from .moon import MOON_SVG
from .services.leakage import compute_leakage, leakage_markdown
from .services.ownership import merge_ownership, generate_apps_script, can_bot_write
from .services.tracker import build_ics, can_transition, get_module1_allowlist, set_module1_allowlist, send_tracker_reminders
from .security import (DEVICE_COOKIE, DEVICE_TTL_SEC, cookie_secure, is_trusted_loopback,
                       sanitize_export_cell, sign_token, verify_token, verify_webhook_hmac)
from datetime import datetime, timezone, timedelta

async def _operator_monitor_loop():
    while True:
        try:
            await asyncio.sleep(int(settings.alert_scan_interval_sec or 60))
            async with SessionLocal() as db:
                await run_operator_checks(db)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[alerts] operator scan failed: {type(e).__name__}: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).limit(1))).scalar_one_or_none()
        if not t:
            t = Tenant(name="Erster Mond", plan_mode="INTERNAL_FREE", daily_limit=1000, deal_value_default=10000.0,
                          preferences_json={"ui_mode_default":"basic","human_lock_default":True,"dry_run_default":True,
                                            "quiet_hours_start":"09:30","quiet_hours_end":"19:30","default_fallbacks":{"Name":"fellow business"}})
            db.add(t)
            await db.flush()
        # seed internal practice campaign (idempotent)
        camp = (await db.execute(select(Campaign).where(Campaign.tenant_id==t.id, Campaign.name=='Erster Mond — Practice Test').limit(1))).scalar_one_or_none()
        if not camp:
            camp = Campaign(tenant_id=t.id, name='Erster Mond — Practice Test', channel='WHATSAPP', status='ACTIVE',
                            owner_category='ERSTER_MOND', created_for='Erster Mond', bundle_type='AUTOMATION_ONLY', monthly_charge_inr=0.0,
                            config_json={'internal_test': True})
            db.add(camp); await db.flush()
            db.add(Template(campaign_id=camp.id, name='Erster Mond Intro (Practice)', channel='WHATSAPP',
                body_template="Hi [Name], this is Erster Mond. We help businesses get a clean website and recover missed leads with WhatsApp/Email follow-up automation. See https://erster-mond.vercel.app/ — if you'd like details, reply YES or visit https://erster-mond.vercel.app/contact",
                fallback_map={'Name':'there'}))
            for name, phone in [(settings.test_contact_1_name, settings.test_contact_1_phone), (settings.test_contact_2_name, settings.test_contact_2_phone)]:
                np = normalize_phone(phone)
                if not np: continue
                exists = (await db.execute(select(Lead).where(Lead.campaign_id==camp.id, Lead.normalized_phone==np).limit(1))).scalar_one_or_none()
                if not exists:
                    db.add(Lead(campaign_id=camp.id, raw_phone=phone, normalized_phone=np, raw_columns_json={'Name': name, 'Phone': np, 'Offer':'Erster Mond services'}, status_color='NONE'))
        await db.commit()
    scanner = asyncio.create_task(_operator_monitor_loop())
    try:
        yield
    finally:
        scanner.cancel()

app = FastAPI(title=settings.app_name, version="0.2.0", description="Lead leakage & revenue recovery automation engine by Erster Mond", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list or ["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web"))
if os.path.isdir(WEB_DIR):
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")





# --- Operator access ---
# The local dashboard (trusted loopback) runs directly with no PIN or API key.
# Remote/script callers may still use ADMIN_API_KEY or a previously signed device cookie.
def _set_device_cookie(resp: Response, request: Request) -> Response:
    resp.headers["Cache-Control"] = "no-store"
    resp.set_cookie(DEVICE_COOKIE, sign_token(f"{int(time.time())}:device:{uuid.uuid4().hex}"),
                    max_age=DEVICE_TTL_SEC, httponly=True, secure=cookie_secure(request),
                    samesite='lax', path='/')
    return resp


def _has_valid_api_key(x_api_key: str | None) -> bool:
    return bool(settings.admin_api_key and x_api_key
                and hmac.compare_digest(x_api_key, settings.admin_api_key))


def require_api_key(request: Request, x_api_key: str | None = Header(default=None)):
    if _has_valid_api_key(x_api_key):
        return True
    if is_trusted_loopback(request):
        return True
    if verify_token(request.cookies.get(DEVICE_COOKIE), DEVICE_TTL_SEC):
        return True
    raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


def _env_target_path() -> Path:
    # Prefer existing repo-root .env; otherwise default to repo-root .env.
    for cand in (Path.cwd() / ".env", Path(__file__).resolve().parents[3] / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if cand.exists():
            return cand
    return Path(__file__).resolve().parents[3] / ".env"


def _reject_env_value(name: str, value: str) -> str:
    text = "" if value is None else str(value)
    if "\n" in text or "\r" in text:
        raise HTTPException(400, f"{name} contains invalid line breaks.")
    return text


def _upsert_env_keys(path: Path, updates: Dict[str, str]) -> Dict[str, Any]:
    """Update only selected keys in .env; preserve unrelated lines/comments/order."""
    safe_updates: Dict[str, str] = {}
    for k, v in updates.items():
        safe_updates[k] = _reject_env_value(k, v)

    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines()
    seen: set[str] = set()
    out: List[str] = []
    for line in lines:
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if m and m.group(1) in safe_updates:
            key = m.group(1)
            out.append(f"{key}={safe_updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, value in safe_updates.items():
        if key not in seen:
            out.append(f"{key}={value}")

    new_text = "\n".join(out)
    if existing.endswith("\n") or not existing:
        new_text += "\n"
    if path.exists() and existing == new_text:
        return {"ok": True, "path": str(path), "created": False, "updated": []}

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{uuid.uuid4().hex}")
    tmp.write_text(new_text, encoding="utf-8", newline="\n")
    os.replace(str(tmp), str(path))
    return {"ok": True, "path": str(path), "created": not bool(existing), "updated": list(safe_updates.keys())}


def _mask_email_config() -> Dict[str, Any]:
    provider = (getattr(settings, "email_provider", "") or "gmail_smtp").strip().lower()
    user = (getattr(settings, "gmail_smtp_user", "") or "").strip()
    pwd_set = bool((getattr(settings, "gmail_smtp_password", "") or ""))
    smtp_host = (getattr(settings, "gmail_smtp_host", "") or "smtp.gmail.com").strip() or "smtp.gmail.com"
    smtp_port = int(getattr(settings, "gmail_smtp_port", 587) or 587)
    resend_key_set = bool((getattr(settings, "resend_api_key", "") or "").strip())
    resend_from = (getattr(settings, "resend_from_email", "") or "").strip()
    resend_configured = resend_key_set and bool(resend_from)
    smtp_configured = bool(user and pwd_set)
    configured = (provider == "resend" and resend_configured) or (provider == "gmail_smtp" and smtp_configured) or (provider == "mock")
    method = "mock"
    if provider == "resend":
        method = "resend"
    elif provider == "gmail_smtp":
        method = "gmail_app_password" if smtp_host.lower() in {"smtp.gmail.com", ""} else "custom_smtp"
    detail = "Mock mode active (no real email sent)."
    if provider == "gmail_smtp":
        detail = f"SMTP configured for {user} via {smtp_host}:{smtp_port}." if smtp_configured else "SMTP is not configured yet."
    elif provider == "resend":
        detail = f"Resend configured for {resend_from}." if resend_configured else "Resend is not configured yet."
    return {
        "ok": True,
        "provider": provider,
        "method": method,
        "gmail_user": user,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_user": user,
        "configured": configured,
        "password_set": pwd_set,
        "resend_from_email": resend_from,
        "resend_key_set": resend_key_set,
        "detail": detail,
    }


def _valid_email_address(value: str, field: str) -> str:
    email = _reject_env_value(field, value).strip().lower()
    if not email or "@" not in email or email.startswith("@") or email.endswith("@"):
        raise HTTPException(400, f"Enter a valid {field.replace('_', ' ')}.")
    return email


def _valid_gmail_address(value: str) -> str:
    return _valid_email_address(value, "gmail_user")


def _normalize_app_password(value: str) -> str:
    pwd = _reject_env_value("gmail_app_password", value)
    normalized = re.sub(r"\s+", "", pwd)
    if len(normalized) != 16:
        raise HTTPException(400, "Google App Password must be 16 characters (spaces optional).")
    return normalized


def _normalize_smtp_port(value: Any, default: int = 587) -> int:
    try:
        port = int(default if value in (None, "") else value)
    except Exception:
        raise HTTPException(400, "SMTP port must be a number.")
    if port < 1 or port > 65535:
        raise HTTPException(400, "SMTP port must be between 1 and 65535.")
    return port


def _normalize_resend_key(value: str) -> str:
    key = _reject_env_value("resend_api_key", (value or "").strip())
    if not key:
        raise HTTPException(400, "Resend API key is required.")
    if not key.startswith("re_") or len(key) < 10:
        raise HTTPException(400, "Resend API key looks invalid (expected it to start with re_).")
    return key


@app.middleware("http")
async def _static_no_cache(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp

class TenantIn(BaseModel):
    name: str
    plan_mode: str = "INTERNAL_FREE"
    daily_limit: int = 500
    deal_value_default: float = 10000.0
    quiet_hours_start: str = "09:30"
    quiet_hours_end: str = "19:30"
    timezone: str = "Asia/Kolkata"
    preferences_json: Dict[str, Any] = Field(default_factory=dict)
    email_from_name: str = ""
    reply_to_email: Optional[str] = None
    email_mode: str = "platform"  # platform relay | own_smtp (phase 2)
    waha_session: Optional[str] = None  # per-tenant WAHA session (cloud mode)
class TenantPrefsIn(BaseModel):
    preferences_json: Dict[str, Any] = Field(default_factory=dict)
class CampaignIn(BaseModel):
    tenant_id: str
    name: str
    campaign_type: str = "OUTREACH"  # OUTREACH|SUPPORT|FEEDBACK|FOLLOW_UP|CUSTOM
    description: Optional[str] = None
    default_country_code: str = "+91"
    channel: str = "WHATSAPP"
    sheet_id: Optional[str] = None
    sheet_url: Optional[str] = None
    daily_limit: int = 200
    max_per_contact: int = 3
    owner_category: str = "CLIENT"  # ERSTER_MOND|PERSONAL|CLIENT
    owner_operator: str = "Unassigned"  # Tamesh | Pratham | Unassigned
    created_for: Optional[str] = None
    bundle_type: str = "AUTOMATION_ONLY"  # AUTOMATION_ONLY|COMBINED_PLAN
    monthly_charge_inr: float = 0.0
    status: str = "DRAFT"
    expires_at: Optional[datetime] = None
    column_ownership_json: Dict[str, str] = Field(default_factory=dict)
    config_json: Dict[str, Any] = Field(default_factory=dict)

class CampaignPatchIn(BaseModel):
    name: Optional[str] = None
    campaign_type: Optional[str] = None
    description: Optional[str] = None
    default_country_code: Optional[str] = None
    channel: Optional[str] = None
    sheet_id: Optional[str] = None
    sheet_url: Optional[str] = None
    status: Optional[str] = None
    owner_category: Optional[str] = None
    owner_operator: Optional[str] = None
    created_for: Optional[str] = None
    bundle_type: Optional[str] = None
    monthly_charge_inr: Optional[float] = None
    expires_at: Optional[datetime] = None
    column_ownership_json: Optional[Dict[str, str]] = None
    config_json: Optional[Dict[str, Any]] = None
class OwnershipIn(BaseModel):
    column_ownership_json: Dict[str, str] = Field(default_factory=dict)
class TemplateIn(BaseModel):
    campaign_id: str
    name: str
    channel: str = "WHATSAPP"  # WHATSAPP|EMAIL|WHATSAPP_CHANNEL (fallback if channels not set)
    channels: Optional[List[str]] = None  # multi-select: ["WHATSAPP", "EMAIL"]
    niche: str = "general"
    weight_pct: int = 100
    sequence_step: int = 1
    is_active: bool = True
    is_global: bool = False
    subject: Optional[str] = None
    body_template: str
    fallback_map: Dict[str, str] = Field(default_factory=dict)
    media_url: Optional[str] = None
    attachments: List[Dict[str, Any]] = Field(default_factory=list)  # [{kind, url, filename, mime, size, caption}]
    opt_out_footer: bool = True  # auto-append settings.opt_out_footer at render (Email/WhatsApp)
    cta_links: List[Dict[str, str]] = Field(default_factory=list)
    # Email HTML template support
    html_body: Optional[str] = None  # sanitized HTML (plain text stays in body_template)
    preheader: Optional[str] = None  # shown next to subject in inbox preview
    inline_images: List[Dict[str, Any]] = Field(default_factory=list)  # [{cid, filename, mime, data_b64 or url, size}]
    include_signature: bool = True  # include Erster Mond signature block in rendered HTML
    updated_by: Optional[str] = None  # last editor name
class TemplatePatchIn(BaseModel):
    name: Optional[str] = None
    channel: Optional[str] = None
    channels: Optional[List[str]] = None
    is_global: Optional[bool] = None
    subject: Optional[str] = None
    body_template: Optional[str] = None
    fallback_map: Optional[Dict[str, str]] = None
    media_url: Optional[str] = None
    attachments: Optional[List[Dict[str, Any]]] = None
    niche: Optional[str] = None
    weight_pct: Optional[int] = None
    sequence_step: Optional[int] = None
    is_active: Optional[bool] = None
    opt_out_footer: Optional[bool] = None
    cta_links: Optional[List[Dict[str, str]]] = None
    html_body: Optional[str] = None
    preheader: Optional[str] = None
    inline_images: Optional[List[Dict[str, Any]]] = None
    include_signature: Optional[bool] = None
    updated_by: Optional[str] = None
class PreviewIn(BaseModel):
    template_body: str
    subject: Optional[str] = None
    fallback_map: Dict[str, str] = Field(default_factory=dict)
    rows: List[Dict[str, Any]]
    opt_out_footer_enabled: Optional[bool] = None
    html_body: Optional[str] = None
    include_signature: Optional[bool] = None
class EmailProviderIn(BaseModel):
    provider: str
    tenant_id: Optional[str] = None


class EmailConfigIn(BaseModel):
    method: str = "gmail_app_password"  # gmail_app_password | custom_smtp | resend | mock
    gmail_user: str = ""
    gmail_app_password: str = ""
    smtp_host: str = ""
    smtp_port: Optional[int] = None
    smtp_user: str = ""
    smtp_password: str = ""
    resend_api_key: str = ""
    resend_from_email: str = ""

class SendIntervalIn(BaseModel):
    email_min_delay_sec: Optional[int] = None
    email_max_delay_sec: Optional[int] = None
    whatsapp_min_delay_sec: Optional[int] = None
    whatsapp_max_delay_sec: Optional[int] = None
class LintIn(BaseModel):
    subject: Optional[str] = None
    body_template: str = ""
    html_body: Optional[str] = None
    channels: Optional[List[str]] = None
    opt_out_footer_enabled: Optional[bool] = None
class SendIn(BaseModel):
    template_id: Optional[str] = None
    dry_run: bool = True
    confirm: bool = False
    force: bool = False
    check_whatsapp: bool = True
    limit: int = 100
    override_daily_cap: bool = False  # Advanced-mode only: bypass the email daily cap (Step 4)
    rotation_mode: Optional[str] = None  # single|random|weighted|sequence (falls back to campaign config)
    template_ids: Optional[List[str]] = None  # rotation pool (defaults to all campaign templates)
    assignments: Optional[List[Dict[str, Any]]] = None  # locked assignments from /send/preview
    lead_uids: Optional[List[str]] = None  # Outreach Queue: send only to these leads
    tier: Optional[str] = None
    min_score: Optional[int] = None
    max_score: Optional[int] = None
    tag: Optional[str] = None
    niche: Optional[str] = None
    city: Optional[str] = None
class QuickSendIn(BaseModel):
    campaign_id: Optional[str] = None
    channel: str = "EMAIL"
    name: str = ""
    phone: str = ""
    country_code: str = "+91"
    email: Optional[str] = None
    niche: Optional[str] = None
    demo_url: Optional[str] = None
    template_id: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None
    html_body: Optional[str] = None
    preheader: Optional[str] = None
    include_signature: bool = True
    dry_run: bool = True
    confirm: bool = False
    force: bool = False
    check_whatsapp: bool = True
class PreviewSendIn(BaseModel):
    template_id: Optional[str] = None
    template_ids: Optional[List[str]] = None
    rotation_mode: Optional[str] = None
    channel: Optional[str] = None
    lead_uids: Optional[List[str]] = None

class SingleLeadIn(BaseModel):
    name: str = ""
    phone: str = ""  # digits only (after country code)
    country_code: str = "+91"
    email: Optional[str] = None
    objective: Optional[str] = None

class SheetImportIn(BaseModel):
    sheet_url: str

class DeliveryIn(BaseModel):
    lead_uid: str
    status: str = "DELIVERED"
    channel: str = "WHATSAPP"
    detail: Optional[str] = None
class ReplyIn(BaseModel):
    lead_uid: str
    message: str
    channel: str = "WHATSAPP"
class LockIn(BaseModel):
    human_lock: bool
    status_color: Optional[str] = None
    note: Optional[str] = None
    owner: Optional[str] = None  # Tamesh | Pratham | Unassigned (assignment only)
class OwnerIn(BaseModel):
    owner: str
class AlertAckIn(BaseModel):
    owner: Optional[str] = None
class OpeningLineIn(BaseModel):
    opening_line: Optional[str] = None
    regenerate: bool = False
class TouchIn(BaseModel):
    channel: str
    status: Optional[str] = None
    sent: Optional[bool] = None
    outcome: Optional[str] = None
    message_text: Optional[str] = None
class SuppressionIn(BaseModel):
    phone: Optional[str] = None
    email: Optional[str] = None
    reason: str = "opt_out"
class TestSendIn(BaseModel):
    phone: str = ""
    name: str = "Test Lead"
    email: Optional[str] = None
    channel: str = "WHATSAPP"
    message: str = "Hi [Name], this is a Labha Sutra test from Erster Mond. Reply YES if received."
    dry_run: bool = True
    confirm: bool = False
    template_id: Optional[str] = None
    subject: Optional[str] = None
    html_body: Optional[str] = None
    preheader: Optional[str] = None
    recipient_ids: List[str] = Field(default_factory=list)
    contact_ids: List[str] = Field(default_factory=list)

class PricingEstimateIn(BaseModel):
    channels: List[str] = Field(default_factory=lambda: ["WHATSAPP"])
    daily_messages: int = 100
    duration_days: int = 30
    contacts: int = 500
    managed: bool = False

@app.get('/health')
async def health(db: AsyncSession = Depends(get_db)):
    gateways = await gateway_status()
    try:
        sending_policy = await policy_payload(db)
    except Exception as e:  # never fail health because of the policy meter
        sending_policy = {"warnings": [f"Safe-sending policy unavailable: {e}"]}
    return {
        "ok": True, "service": settings.app_name, "env": settings.env, "version": "0.2.0",
        "gateways": gateways,
        "whatsapp_mode": gateways["whatsapp_mode"],
        "email_mode": gateways["email_mode"],
        "email_provider": gateways.get("email_provider", "gmail_smtp"),
        "deployment_mode": settings.deployment_mode,
        "sending_policy": sending_policy,
    }

@app.get('/favicon.ico', include_in_schema=False)
async def favicon():
    return Response(content=MOON_SVG, media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=3600"})

@app.get('/moon.svg', include_in_schema=False)
async def moon_svg():
    return Response(content=MOON_SVG, media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=3600"})

@app.get('/api')
async def api_root():
    return {"ok": True, "message": "Labha Sutra API", "docs": "/docs", "health": "/health"}

@app.get('/')
async def index():
    index_path = os.path.join(WEB_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"ok": True, "message": "Labha Sutra API running. See /docs"}

@app.get('/dashboard')
async def dashboard():
    path = os.path.join(WEB_DIR, "dashboard.html")
    return FileResponse(path) if os.path.exists(path) else RedirectResponse('/')

# --- Admin hub (PIN-free local access; status endpoint kept for clients/tests) ---
@app.get('/api/admin/session')
async def admin_session(request: Request, x_api_key: str | None = Header(default=None)):
    if _has_valid_api_key(x_api_key):
        authed, trusted = True, "api_key"
    elif is_trusted_loopback(request):
        authed, trusted = True, "loopback"
    elif verify_token(request.cookies.get(DEVICE_COOKIE), DEVICE_TTL_SEC):
        authed, trusted = True, "device"
    else:
        authed, trusted = False, "none"
    resp = JSONResponse({"ok": True, "authenticated": authed, "trusted": trusted},
                        headers={"Cache-Control": "no-store"})
    if authed and trusted in {"loopback", "device"}:
        return _set_device_cookie(resp, request)
    return resp

@app.get('/api/admin/hub')
async def admin_hub(db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    rows = (await db.execute(select(Campaign).order_by(Campaign.created_at.desc()))).scalars().all()
    def serialize(c: Campaign):
        return {
            "id": c.id, "name": c.name, "status": c.status, "channel": c.channel,
            "owner_category": c.owner_category, "created_for": c.created_for,
            "bundle_type": c.bundle_type, "monthly_charge_inr": c.monthly_charge_inr,
            "daily_limit": c.daily_limit, "expires_at": c.expires_at.isoformat() if c.expires_at else None,
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "tenant_id": c.tenant_id,
        }
    grouped = {"erster_mond": [], "personal": [], "clients": []}
    for c in rows:
        item = serialize(c)
        cat = (c.owner_category or 'CLIENT').upper()
        if cat == 'ERSTER_MOND': grouped['erster_mond'].append(item)
        elif cat == 'PERSONAL': grouped['personal'].append(item)
        else: grouped['clients'].append(item)
    return {"ok": True, "groups": grouped, "counts": {k: len(v) for k,v in grouped.items()}}

# --- Pricing estimate (self-serve automation only) ---
@app.post('/api/pricing/estimate')
async def pricing_estimate(payload: PricingEstimateIn):
    channels = [str(c).upper() for c in (payload.channels or ['WHATSAPP']) if str(c).upper() in {'WHATSAPP','EMAIL'}]
    if not channels:
        channels = ['WHATSAPP']
    daily = max(1, min(int(payload.daily_messages or 1), 50000))
    days = max(1, min(int(payload.duration_days or 30), 3650))
    contacts = max(1, min(int(payload.contacts or 1), 1000000))
    # Simple transparent INR estimate (platform/ops; provider pass-through may apply)
    per_channel_base = {'WHATSAPP': 499, 'EMAIL': 199}
    per_msg = {'WHATSAPP': 0.35, 'EMAIL': 0.02}
    setup_fee = 0
    platform_monthly = sum(per_channel_base.get(c, 299) for c in channels)
    msg_cost = sum(daily * days * per_msg.get(c, 0.1) for c in channels)
    # volume discount
    discount = 0.10 if daily * days > 10000 else 0.0
    subtotal = setup_fee + platform_monthly * max(1, round(days/30)) + msg_cost
    discount_amt = round(subtotal * discount, 2)
    total = round(subtotal - discount_amt, 2)
    return {
        "ok": True,
        "currency": "INR",
        "inputs": {"channels": channels, "daily_messages": daily, "duration_days": days, "contacts": contacts},
        "breakdown": {
            "setup_fee": setup_fee,
            "platform_monthly_per_channel": per_channel_base,
            "platform_fee": round(platform_monthly * max(1, round(days/30)), 2),
            "estimated_message_cost": round(msg_cost, 2),
            "volume_discount": discount_amt,
        },
        "total_estimate_inr": total,
        "notes": [
            "Estimate for Erster Mond automation platform/setup. Actual WhatsApp/email provider charges may apply.",
            "Self-serve includes sheet/CSV import, templates, dry-run, and safety controls.",
            "For managed setup or combined website + automation + E2MC/SEO/CRM, use the combined plan."
        ]
    }

# Tenants
@app.post('/tenants')
async def create_tenant(payload: TenantIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    t = Tenant(**payload.model_dump()); db.add(t); await db.commit(); await db.refresh(t); return t

@app.get('/tenants')
async def list_tenants(db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(Tenant).order_by(Tenant.created_at.desc()))).scalars().all()

@app.patch('/tenants/{tenant_id}/preferences')
async def update_tenant_prefs(tenant_id: str, payload: TenantPrefsIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    t = await db.get(Tenant, tenant_id)
    if not t: raise HTTPException(404, 'Tenant not found')
    prefs = dict(t.preferences_json or {}); prefs.update(payload.preferences_json or {})
    t.preferences_json = prefs
    await db.commit(); await db.refresh(t); return t

ALLOWED_CAMPAIGN_TYPES = {"OUTREACH", "SUPPORT", "FEEDBACK", "FOLLOW_UP", "CUSTOM"}
ALLOWED_CAMPAIGN_STATUSES = {"DRAFT", "ACTIVE", "PAUSED", "EXPIRED", "ARCHIVED", "COMPLETED"}

def _norm_campaign_type(value: str | None) -> str:
    v = str(value or "OUTREACH").upper().strip()
    return v if v in ALLOWED_CAMPAIGN_TYPES else "CUSTOM"

def _norm_campaign_status(value: str | None) -> str:
    v = str(value or "DRAFT").upper().strip()
    return v if v in ALLOWED_CAMPAIGN_STATUSES else "DRAFT"

# Campaigns
@app.post('/campaigns')
async def create_campaign(payload: CampaignIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    tenant = await db.get(Tenant, payload.tenant_id)
    if not tenant: raise HTTPException(404, 'Tenant not found')
    data = payload.model_dump()
    data['campaign_type'] = _norm_campaign_type(data.get('campaign_type'))
    data['status'] = _norm_campaign_status(data.get('status'))
    if not data.get('column_ownership_json'):
        data['column_ownership_json'] = merge_ownership({}, [])
    c = Campaign(**data); db.add(c); await db.commit(); await db.refresh(c); return c

@app.get('/campaigns')
async def list_campaigns(tenant_id: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Campaign).order_by(Campaign.created_at.desc())
    if tenant_id: q = q.where(Campaign.tenant_id == tenant_id)
    rows = (await db.execute(q)).scalars().all()
    out = []
    for c in rows:
        leads = (await db.execute(select(func.count()).select_from(Lead).where(Lead.campaign_id == c.id))).scalar() or 0
        sent = (await db.execute(select(func.count()).select_from(SendLog).where(SendLog.campaign_id == c.id, SendLog.status.in_(["SENT", "DELIVERED", "MOCK_SENT"])))).scalar() or 0
        failed = (await db.execute(select(func.count()).select_from(SendLog).where(SendLog.campaign_id == c.id, SendLog.status.in_(["FAILED", "INVALID_PHONE", "NOT_ON_WHATSAPP", "BLOCKED", "SKIPPED"])))).scalar() or 0
        replies = (await db.execute(select(func.count()).select_from(Event).join(Lead, Event.lead_id == Lead.id).where(Lead.campaign_id == c.id, Event.event_type == "REPLIED"))).scalar() or 0
        item = {k: v for k, v in c.__dict__.items() if not k.startswith('_')}
        item["stats"] = {"leads": int(leads), "sent": int(sent), "failed_or_skipped": int(failed), "replies": int(replies)}
        out.append(item)
    return out

@app.get('/campaigns/{campaign_id}')
async def get_campaign(campaign_id: str, db: AsyncSession = Depends(get_db)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    leads = (await db.execute(select(func.count()).select_from(Lead).where(Lead.campaign_id == c.id))).scalar() or 0
    sent = (await db.execute(select(func.count()).select_from(SendLog).where(SendLog.campaign_id == c.id, SendLog.status.in_(["SENT", "DELIVERED", "MOCK_SENT"])))).scalar() or 0
    failed = (await db.execute(select(func.count()).select_from(SendLog).where(SendLog.campaign_id == c.id, SendLog.status.in_(["FAILED", "INVALID_PHONE", "NOT_ON_WHATSAPP", "BLOCKED", "SKIPPED"])))).scalar() or 0
    replies = (await db.execute(select(func.count()).select_from(Event).join(Lead, Event.lead_id == Lead.id).where(Lead.campaign_id == c.id, Event.event_type == "REPLIED"))).scalar() or 0
    item = {k: v for k, v in c.__dict__.items() if not k.startswith('_')}
    item["stats"] = {"leads": int(leads), "sent": int(sent), "failed_or_skipped": int(failed), "replies": int(replies)}
    return item

@app.patch('/campaigns/{campaign_id}')
async def patch_campaign(campaign_id: str, payload: CampaignPatchIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    data = payload.model_dump(exclude_unset=True)
    if 'campaign_type' in data and data['campaign_type'] is not None:
        data['campaign_type'] = _norm_campaign_type(data['campaign_type'])
    if 'status' in data and data['status'] is not None:
        data['status'] = _norm_campaign_status(data['status'])
    if 'column_ownership_json' in data and data['column_ownership_json'] is not None:
        data['column_ownership_json'] = merge_ownership(data['column_ownership_json'], list((data['column_ownership_json'] or {}).keys()))
    for k,v in data.items():
        setattr(c, k, v)
    await db.commit(); await db.refresh(c); return c

@app.delete('/campaigns/{campaign_id}')
async def delete_campaign(campaign_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    await db.delete(c)
    await db.commit()
    return {"ok": True, "deleted": campaign_id}

@app.patch('/campaigns/{campaign_id}/status')
async def update_campaign_status(campaign_id: str, status: str = Query(..., pattern="^(DRAFT|ACTIVE|PAUSED|EXPIRED|ARCHIVED|COMPLETED)$"), db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    c.status = status; await db.commit(); return {"ok": True, "campaign_id": c.id, "status": c.status}

@app.get('/campaigns/{campaign_id}/ownership')
async def get_ownership(campaign_id: str, db: AsyncSession = Depends(get_db)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    # infer columns from leads
    cols = []
    leads = (await db.execute(select(Lead).where(Lead.campaign_id == campaign_id).limit(50))).scalars().all()
    for l in leads:
        for k in (l.raw_columns_json or {}).keys():
            if k not in cols: cols.append(k)
    merged = merge_ownership(c.column_ownership_json or {}, cols)
    return {"campaign_id": campaign_id, "columns": cols, "column_ownership_json": merged}

@app.put('/campaigns/{campaign_id}/ownership')
async def put_ownership(campaign_id: str, payload: OwnershipIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    # validate values
    clean = {str(k): str(v).upper() for k, v in (payload.column_ownership_json or {}).items() if str(v).upper() in {'BOT','USER','BOTH'}}
    c.column_ownership_json = merge_ownership(clean, list(clean.keys()))
    await db.commit(); return {"ok": True, "campaign_id": campaign_id, "column_ownership_json": c.column_ownership_json}

@app.get('/campaigns/{campaign_id}/apps-script')
async def get_apps_script(campaign_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    ownership = merge_ownership(c.column_ownership_json or {}, [])
    script = generate_apps_script(sheet_id=c.sheet_id or 'YOUR_SHEET_ID', api_base='http://localhost:8000', api_key_placeholder='PASTE_YOUR_ADMIN_API_KEY', ownership=ownership)
    return PlainTextResponse(script, media_type='text/plain')

# Templates
UPLOAD_DIR = Path(__file__).resolve().parents[1] / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_CHANNELS = {"WHATSAPP", "EMAIL", "WHATSAPP_CHANNEL"}
UPLOAD_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".pdf": "application/pdf", ".txt": "text/plain", ".csv": "text/csv",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".mp4": "video/mp4",
}

def _normalize_channels(channels, fallback):
    raw = channels if channels else ([fallback] if fallback else ["WHATSAPP"])
    out = []
    for c in raw:
        cu = str(c).upper().strip()
        if cu in ALLOWED_CHANNELS and cu not in out:
            out.append(cu)
    if raw and not out:
        raise HTTPException(400, f"Unsupported channel(s): {raw}. Supported: WHATSAPP, EMAIL, WHATSAPP_CHANNEL")
    return out or ["WHATSAPP"]

def _attachment_kind(mime: str) -> str:
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    return "document"

def _normalize_attachments(raw) -> List[Dict[str, Any]]:
    out = []
    for att in (raw or []):
        if not isinstance(att, dict):
            continue
        url = str(att.get("url") or "").strip()
        if not url:
            continue
        guessed = mimetypes.guess_type(url.split("?")[0])[0] or ""
        mime = str(att.get("mime") or att.get("mimetype") or guessed or "application/octet-stream")
        filename = str(att.get("filename") or Path(url.split("?")[0]).name or "attachment")
        kind = str(att.get("kind") or "").strip().lower()
        if kind not in ("image", "document", "video"):
            kind = _attachment_kind(mime)
        try:
            size = int(att.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        out.append({"kind": kind, "url": url, "filename": filename, "mime": mime,
                    "size": size, "caption": str(att.get("caption") or "")})
    return out

def _template_kwargs(data: Dict[str, Any]) -> Dict[str, Any]:
    data = dict(data)
    channels = _normalize_channels(data.pop("channels", None), data.pop("channel", None))
    attachments = _normalize_attachments(data.pop("attachments", None))
    data["channel"] = channels[0]
    data["channels_json"] = channels
    data["attachments_json"] = attachments
    data["niche"] = normalize_niche(data.get("niche"))
    try:
        data["weight_pct"] = max(0, min(100, int(data.get("weight_pct", 100) if data.get("weight_pct") is not None else 100)))
    except (TypeError, ValueError):
        data["weight_pct"] = 100
    try:
        data["sequence_step"] = max(1, int(data.get("sequence_step", 1) or 1))
    except (TypeError, ValueError):
        data["sequence_step"] = 1
    data["is_active"] = bool(data.get("is_active", True))
    # Email HTML template support fields
    data["html_body"] = data.get("html_body") if data.get("html_body") is not None else None
    data["preheader"] = data.get("preheader") if data.get("preheader") is not None else None
    _inline = data.pop("inline_images", None)
    data["inline_images_json"] = _inline if _inline is not None else []
    data["include_signature"] = bool(data.get("include_signature", True))
    if attachments:
        data["media_url"] = attachments[0]["url"]
    return data

def _delete_local_attachment_files(tpl: Template):
    urls = {str(a.get("url") or "") for a in (tpl.attachments_json or []) if isinstance(a, dict)}
    if tpl.media_url:
        urls.add(str(tpl.media_url))
    for url in urls:
        if url.startswith("/uploads/"):
            try:
                (UPLOAD_DIR / Path(url).name).unlink(missing_ok=True)
            except OSError:
                pass

@app.post('/templates')
async def create_template(payload: TemplateIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, payload.campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    data = _template_kwargs(payload.model_dump())
    # Sanitize HTML body on save (email HTML templates only)
    if data.get('html_body') is not None:
        from .services.html_sanitize import sanitize_html
        data['html_body'] = sanitize_html(data['html_body'])
    data['is_global'] = bool(data.get('is_global', False))
    t = Template(**data); db.add(t); await db.commit(); await db.refresh(t); return t

@app.get('/templates')
async def list_templates(campaign_id: str | None = None, search: str | None = None,
                         include_deleted: bool = False, trashed_only: bool = False,
                         channels: str | None = None, match_all: bool = False,
                         global_only: bool = False, campaign_only: bool = False,
                         has_attachments: bool = False, has_subject: bool = False,
                         field: str = "any",
                         db: AsyncSession = Depends(get_db)):
    q = select(Template).order_by(Template.created_at.desc())
    if campaign_id: q = q.where(Template.campaign_id == campaign_id)
    if trashed_only:
        q = q.where(Template.deleted_at.is_not(None))
    elif not include_deleted:
        q = q.where(Template.deleted_at.is_(None))
    items = (await db.execute(q)).scalars().all()

    def _channels_of(t: Template):
        return {str(c).upper() for c in (t.channels_json or ([t.channel] if t.channel else []))}

    # Channel filter checkboxes: empty = no filter; otherwise OR (or AND with match_all)
    wanted_channels = {c.strip().upper() for c in (channels or "").split(",") if c.strip() in ALLOWED_CHANNELS}
    if wanted_channels:
        if match_all:
            items = [t for t in items if wanted_channels.issubset(_channels_of(t))]
        else:
            items = [t for t in items if _channels_of(t) & wanted_channels]
    if global_only:
        items = [t for t in items if t.is_global]
    if campaign_only:
        items = [t for t in items if campaign_id and t.campaign_id == campaign_id]
    if has_attachments:
        items = [t for t in items if (t.attachments_json or []) or t.media_url]
    if has_subject:
        items = [t for t in items if (t.subject or "").strip()]

    if search:
        term = search.strip().lower()
        fld = (field or "any").strip().lower()
        def _att_names(t: Template):
            return [str(a.get("filename") or "").lower() for a in (t.attachments_json or []) if isinstance(a, dict)]
        def _matches(t: Template) -> bool:
            if fld == "name":
                return term in (t.name or "").lower()
            if fld == "subject":
                return term in (t.subject or "").lower()
            if fld == "body":
                return term in (t.body_template or "").lower()
            if fld == "attachment":
                return any(term in n for n in _att_names(t)) or term in (t.media_url or "").lower()
            return (term in (t.name or '').lower()
                    or term in (t.subject or '').lower()
                    or term in (t.body_template or '').lower()
                    or term in (t.channel or '').lower()
                    or any(term in str(ch).lower() for ch in (t.channels_json or []))
                    or any(term in n for n in _att_names(t))
                    or (t.is_global and 'global' in term)
                    or (t.deleted_at is not None and term in ('trash', 'deleted')))
        items = [t for t in items if _matches(t)]
    return items

@app.post('/templates/{template_id}/use')
async def use_template(template_id: str, payload: Dict[str, str], db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Copy a template (especially a global one) into a campaign."""
    tpl = (await db.execute(select(Template).where(Template.id == template_id))).scalar_one_or_none()
    if not tpl or tpl.deleted_at is not None: raise HTTPException(404, 'Template not found')
    camp_id = payload.get('campaign_id')
    if not camp_id: raise HTTPException(400, 'campaign_id is required')
    camp = await db.get(Campaign, camp_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    existing = (await db.execute(select(Template).where(Template.name == tpl.name, Template.campaign_id == camp.id, Template.deleted_at.is_(None)))).scalar_one_or_none()
    if existing:
        return {"ok": True, "template": existing, "already_in_campaign": True}
    channels = tpl.channels_json or ([tpl.channel] if tpl.channel else [])
    t = Template(
        campaign_id=camp.id, name=tpl.name, channel=channels[0] if channels else 'WHATSAPP',
        channels_json=list(channels), is_global=False,
        subject=tpl.subject, body_template=tpl.body_template, fallback_map=tpl.fallback_map or {},
        media_url=tpl.media_url, attachments_json=[dict(a) for a in (tpl.attachments_json or []) if isinstance(a, dict)],
        niche=getattr(tpl, "niche", "general") or "general", weight_pct=getattr(tpl, "weight_pct", 100),
        sequence_step=getattr(tpl, "sequence_step", 1), is_active=getattr(tpl, "is_active", True),
        cta_links=tpl.cta_links or [],
        html_body=tpl.html_body, preheader=tpl.preheader,
        inline_images_json=[dict(i) for i in (tpl.inline_images_json or []) if isinstance(i, dict)],
        include_signature=getattr(tpl, "include_signature", True),
    )
    db.add(t); await db.commit(); await db.refresh(t)
    return {"ok": True, "template": t, "already_in_campaign": False}

@app.patch('/templates/{template_id}')
async def patch_template(template_id: str, payload: TemplatePatchIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Rename / edit a template (body, channels, fallbacks, attachments, rotation settings...)."""
    tpl = (await db.execute(select(Template).where(Template.id == template_id))).scalar_one_or_none()
    if not tpl or tpl.deleted_at is not None: raise HTTPException(404, 'Template not found')
    data = payload.model_dump(exclude_unset=True)
    if 'name' in data:
        if not str(data['name'] or '').strip():
            raise HTTPException(400, 'Template name cannot be empty')
        data['name'] = str(data['name']).strip()
    if 'channels' in data or 'channel' in data:
        channels = _normalize_channels(data.pop('channels', None), data.pop('channel', None))
        tpl.channels_json = channels
        tpl.channel = channels[0]
    if 'niche' in data and data['niche'] is not None:
        data['niche'] = normalize_niche(data['niche'])
    if 'weight_pct' in data and data['weight_pct'] is not None:
        try:
            data['weight_pct'] = max(0, min(100, int(data['weight_pct'])))
        except (TypeError, ValueError):
            raise HTTPException(400, 'weight_pct must be an integer 0-100')
    if 'sequence_step' in data and data['sequence_step'] is not None:
        try:
            data['sequence_step'] = max(1, int(data['sequence_step']))
        except (TypeError, ValueError):
            raise HTTPException(400, 'sequence_step must be a positive integer')
    attachments_given = 'attachments' in data
    if attachments_given:
        atts = _normalize_attachments(data.pop('attachments'))
        tpl.attachments_json = atts
        if atts:
            tpl.media_url = atts[0]['url']
        elif 'media_url' not in data:
            tpl.media_url = None
    # Map inline_images -> inline_images_json
    if 'inline_images' in data:
        data['inline_images_json'] = data.pop('inline_images')
    # html_body: sanitize on save and keep a 1-step rollback
    if 'html_body' in data:
        tpl.prev_html_body = tpl.html_body
        if data['html_body'] is not None:
            from .services.html_sanitize import sanitize_html
            data['html_body'] = sanitize_html(data['html_body'])
    for k, v in data.items():
        setattr(tpl, k, v)
    await db.commit(); await db.refresh(tpl); return tpl

@app.delete('/templates/{template_id}')
async def delete_template(template_id: str, permanent: bool = False, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Default: soft delete (move to Trash, restorable). permanent=true: hard delete, Trash only."""
    tpl = (await db.execute(select(Template).where(Template.id == template_id))).scalar_one_or_none()
    if not tpl: raise HTTPException(404, 'Template not found')
    if permanent:
        if tpl.deleted_at is None:
            raise HTTPException(409, 'Move the template to Trash first, then delete it forever.')
        _delete_local_attachment_files(tpl)
        await db.delete(tpl); await db.commit()
        return {"ok": True, "deleted": "permanent", "id": template_id}
    if tpl.deleted_at is None:
        tpl.deleted_at = datetime.now(timezone.utc)
        await db.commit(); await db.refresh(tpl)
    return {"ok": True, "deleted": "soft", "template": tpl}

@app.post('/templates/{template_id}/restore')
async def restore_template(template_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    tpl = (await db.execute(select(Template).where(Template.id == template_id))).scalar_one_or_none()
    if not tpl: raise HTTPException(404, 'Template not found')
    tpl.deleted_at = None
    await db.commit(); await db.refresh(tpl)
    return {"ok": True, "template": tpl}

IMAGE_UPLOAD_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_INLINE_IMAGE_BYTES = 5 * 1024 * 1024


def _validate_inline_image(content: bytes, filename: str) -> str:
    """Validate inline image upload: extension, magic bytes, max 5 MB. Returns the extension."""
    ext = Path(filename or '').suffix.lower()
    if ext not in IMAGE_UPLOAD_EXTS:
        raise HTTPException(400, f"Unsupported image type '{ext or filename}'. Allowed: .png, .jpg, .jpeg, .webp")
    if not content:
        raise HTTPException(400, 'Uploaded file is empty')
    if len(content) > MAX_INLINE_IMAGE_BYTES:
        raise HTTPException(413, f"Image is {len(content)//1024} KB — max is 5 MB")
    if ext == '.png':
        if not content.startswith(b'\x89PNG\r\n\x1a\n'):
            raise HTTPException(400, 'Invalid PNG data (magic bytes mismatch)')
    elif ext in ('.jpg', '.jpeg'):
        if not content.startswith(b'\xff\xd8\xff'):
            raise HTTPException(400, 'Invalid JPEG data (magic bytes mismatch)')
    else:  # .webp
        if len(content) < 12 or content[:4] != b'RIFF' or content[8:12] != b'WEBP':
            raise HTTPException(400, 'Invalid WEBP data (magic bytes mismatch)')
    return ext


def _strip_image_exif(data: bytes, ext: str) -> bytes:
    """Strip EXIF metadata (JPEG) using Pillow; other formats returned unchanged."""
    if ext not in ('.jpg', '.jpeg'):
        return data
    import io
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    img.load()
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=90)
    return buf.getvalue()


@app.post('/templates/{template_id}/images')
async def upload_template_image(template_id: str, file: UploadFile = File(...), db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Upload an inline image for an EMAIL template. Max 5 MB, magic-byte validation, EXIF stripped on save."""
    tpl = (await db.execute(select(Template).where(Template.id == template_id))).scalar_one_or_none()
    if not tpl or tpl.deleted_at is not None:
        raise HTTPException(404, 'Template not found')
    content = await file.read()
    ext = _validate_inline_image(content, file.filename or '')
    data = _strip_image_exif(content, ext)
    stored = f"{uuid.uuid4().hex}{ext}"
    (UPLOAD_DIR / stored).write_bytes(data)
    mime = UPLOAD_MIME.get(ext) or 'image/png'
    entry = {"cid": stored, "filename": stored, "mime": mime, "url": f"/uploads/{stored}", "size": len(data)}
    if not isinstance(tpl.inline_images_json, list):
        tpl.inline_images_json = []
    tpl.inline_images_json.append(entry)
    await db.commit(); await db.refresh(tpl)
    warnings = []
    if len(data) > 200 * 1024:
        warnings.append(f"Image is {len(data)//1024} KB — larger than 200 KB (spam filters dislike heavy images).")
    try:
        import io as _io
        from PIL import Image as _Image
        _im = _Image.open(_io.BytesIO(data))
        _w, _h = _im.size
        if max(_w, _h) > 600:
            warnings.append(f"Image is {_w}x{_h} px — larger than 600px (spam filters dislike oversized images).")
    except Exception:
        pass
    return {"ok": True, "template": tpl.id, "image": entry, "warnings": warnings}

@app.post('/templates/attachments')
async def upload_template_attachment(file: UploadFile = File(...), _=Depends(require_api_key)):
    """Upload an image/PDF/document for a template. Stored under uploads/ with an unguessable name."""
    content = await file.read()
    ext = Path(file.filename or '').suffix.lower()
    mime = UPLOAD_MIME.get(ext)
    if not mime:
        allowed = ", ".join(sorted(UPLOAD_MIME))
        raise HTTPException(400, f"Unsupported file type '{ext or file.filename}'. Allowed: {allowed}")
    if not content:
        raise HTTPException(400, 'Uploaded file is empty')
    max_bytes = int(settings.upload_max_mb) * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(413, f"File is {len(content)//1024} KB — max is {settings.upload_max_mb} MB")
    stored = f"{uuid.uuid4().hex}{ext}"
    (UPLOAD_DIR / stored).write_bytes(content)
    return {"ok": True, "filename": stored, "original_filename": file.filename, "mime": mime,
            "size": len(content), "kind": _attachment_kind(mime), "url": f"/uploads/{stored}"}

@app.get('/uploads/{stored_name}', include_in_schema=False)
async def serve_upload(stored_name: str):
    path = UPLOAD_DIR / Path(stored_name).name
    if not path.is_file():
        raise HTTPException(404, 'File not found')
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")

# --- WhatsApp session / QR (per-tenant in cloud mode, global default in local mode) ---
async def _resolve_wa_session(session: str | None, tenant_id: str | None, db: AsyncSession) -> str:
    if session and str(session).strip():
        return str(session).strip()
    if tenant_id:
        t = await db.get(Tenant, tenant_id)
        if t and t.waha_session:
            return t.waha_session
    return settings.waha_session

async def _waha_qr_payload(session_name: str | None = None, *, auto_start: bool = True, force_restart: bool = False) -> Dict[str, Any]:
    import asyncio

    name = (session_name or settings.waha_session or "default").strip() or "default"
    status = await waha_session_status(name)
    state = str((status or {}).get("status") or "").upper()
    if state == "WORKING" and not force_restart:
        return {"ok": True, "session": name, "qr": None, "status": status, "state": state,
                "detail": f"WhatsApp session '{name}' is already connected."}
    started = False
    needs_restart = False
    if force_restart or (auto_start and (not bool((status or {}).get("exists")) or state in {"FAILED", "STOPPED"})):
        started_info = await waha_create_session(name, force_restart=bool(force_restart or state == "FAILED"))
        started = bool(started_info.get("ok"))
        try:
            await ensure_waha_webhook(name)
        except Exception:
            pass
        await asyncio.sleep(2.0)
        status = await waha_session_status(name)
        state = str((status or {}).get("status") or "").upper()

    if state == "STARTING":
        await asyncio.sleep(2.0)
        status = await waha_session_status(name)
        state = str((status or {}).get("status") or "").upper()

    qr = await waha_get_qr(name)
    retried = False
    if not bool(qr.get("ok")) and auto_start and not qr.get("needs_restart") and state != "FAILED":
        detail = str(qr.get("detail") or "").lower()
        if "unreachable" not in detail and (status or {}).get("reachable", True) is not False:
            await waha_create_session(name)
            try:
                await ensure_waha_webhook(name)
            except Exception:
                pass
            await asyncio.sleep(2.0)
            status = await waha_session_status(name)
            state = str((status or {}).get("status") or "").upper()
            qr = await waha_get_qr(name)
            retried = True

    qr_value = str(qr.get("qr") or "") if isinstance(qr, dict) else ""
    ok = bool(qr.get("ok")) and (qr_value.startswith("data:image") or qr_value.startswith("http"))
    if state == "WORKING":
        return {"ok": True, "session": name, "qr": None, "status": status, "state": state,
                "detail": f"WhatsApp session '{name}' is already connected.", "started": started, "retried": retried}
    needs_restart = bool((qr or {}).get("needs_restart")) or state == "FAILED"
    detail = (qr.get("detail") if isinstance(qr, dict) else None) or (status or {}).get("detail") or "No QR available."
    if not (status or {}).get("reachable", True):
        detail = (status or {}).get("detail") or "WAHA is unreachable. Start WAHA and try again."
    if needs_restart:
        detail = f"WAHA session '{name}' failed. Click Restart session to reset it."
    elif state == "STARTING" and not ok:
        detail = "Starting WhatsApp engine... retrying QR. " + str(detail)
    return {"ok": ok, "session": name, "qr": qr_value if ok else None, "status": status, "state": state,
            "detail": detail, "started": started, "retried": retried, "needs_restart": needs_restart}


@app.get('/whatsapp/session/status')
async def whatsapp_session_status(session: str | None = None, tenant_id: str | None = None, db: AsyncSession = Depends(get_db)):
    name = await _resolve_wa_session(session, tenant_id, db)
    info = await waha_session_status(name)
    return {"session": name, "deployment_mode": settings.deployment_mode, **info}

@app.post('/whatsapp/session/start')
async def whatsapp_session_start(payload: Optional[Dict[str, Any]] = None, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    payload = payload or {}
    name = await _resolve_wa_session(payload.get('session'), payload.get('tenant_id'), db)
    info = await waha_create_session(name)
    try:
        await ensure_waha_webhook(name)
    except Exception:
        pass
    status = await waha_session_status(name)
    return {"session": name, "deployment_mode": settings.deployment_mode, "status": status, **info}

@app.get('/whatsapp/session/qr')
async def whatsapp_session_qr(session: str | None = None, tenant_id: str | None = None, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    name = await _resolve_wa_session(session, tenant_id, db)
    payload = await _waha_qr_payload(name, auto_start=True)
    # Always return clean JSON (legacy frontend expects qr/detail; no 502 for expected states).
    return {"session": name, "deployment_mode": settings.deployment_mode, **payload}

@app.post('/whatsapp/session/stop')
async def whatsapp_session_stop(payload: Optional[Dict[str, Any]] = None, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    payload = payload or {}
    name = await _resolve_wa_session(payload.get('session'), payload.get('tenant_id'), db)
    info = await waha_stop_session(name)
    return {"session": name, **info}

@app.post('/whatsapp/session/webhooks')
async def register_whatsapp_webhook(payload: Optional[Dict[str, Any]] = None, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Register Labha's inbound webhook (replies + delivery receipts) on a WAHA session."""
    payload = payload or {}
    name = await _resolve_wa_session(payload.get('session'), payload.get('tenant_id'), db)
    info = await ensure_waha_webhook(name, payload.get('webhook_url'))
    return {"session": name, **info}

@app.post('/templates/preview')
async def preview_template(payload: PreviewIn):
    from .services.html_sanitize import sanitize_html
    from .services.parser import render_template_html
    previews = []
    for row in payload.rows[:3]:
        rendered = render_template(payload.template_body, row, payload.fallback_map)
        footer = (settings.opt_out_footer or "").strip()
        if payload.opt_out_footer_enabled and footer and footer.lower() not in rendered.lower():
            rendered = rendered.rstrip() + "\n\n" + footer
        item = {
            "input": row,
            "subject": render_template(payload.subject or "", row, payload.fallback_map) if payload.subject else None,
            "body": rendered,
        }
        if payload.html_body is not None:
            # HTML preview: render variables with HTML escaping, then sanitize
            import html as _html
            html_rendered = sanitize_html(render_template_html(payload.html_body, row, payload.fallback_map))
            if payload.include_signature:
                from .services.erster_mond_signature import erster_mond_signature_html
                sig = sanitize_html(erster_mond_signature_html(include_signature=True))
                if sig and sig not in html_rendered:
                    html_rendered = html_rendered.rstrip() + sig
            # append opt-out footer if enabled and not present
            if payload.opt_out_footer_enabled and footer and footer.lower() not in html_rendered.lower():
                html_rendered = html_rendered.rstrip() + f"<br><br><em>{_html.escape(footer)}</em>"
            item["html"] = html_rendered
        previews.append(item)
    return {"count": len(previews), "previews": previews}

@app.post('/campaigns/{campaign_id}/send/preview')
async def send_preview(campaign_id: str, payload: PreviewSendIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Dry-run preview: per-lead template/demo/competitor selection. Writes nothing."""
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    tenant = await db.get(Tenant, camp.tenant_id)
    anchor_id = payload.template_id or ((payload.template_ids or [None])[0])
    if not anchor_id: raise HTTPException(400, 'template_id is required for preview')
    anchor = await db.get(Template, anchor_id)
    if not anchor or anchor.campaign_id != camp.id or anchor.deleted_at is not None:
        raise HTTPException(404, 'Template not found for this campaign')
    channel = (payload.channel or anchor.channel or "WHATSAPP").upper()
    if channel not in ("WHATSAPP", "EMAIL"):
        raise HTTPException(400, 'Preview channel must be WHATSAPP or EMAIL')
    mode = (payload.rotation_mode or (camp.config_json or {}).get("rotation_mode") or "single").lower()
    if mode not in ROTATION_MODES:
        raise HTTPException(400, f"rotation_mode must be one of: {', '.join(ROTATION_MODES)}")
    if payload.template_ids:
        pool_all = [t for t in (await db.execute(select(Template).where(
            Template.id.in_(payload.template_ids), Template.campaign_id == camp.id,
            Template.deleted_at.is_(None)))).scalars().all()]
        if anchor not in pool_all:
            pool_all.append(anchor)
    else:
        pool_all = (await db.execute(select(Template).where(
            Template.campaign_id == camp.id, Template.deleted_at.is_(None)))).scalars().all()
    _lq = select(Lead).where(Lead.campaign_id == camp.id)
    if payload.lead_uids:
        _lq = _lq.where(Lead.lead_uid.in_(list(payload.lead_uids)))
    leads = (await db.execute(_lq.order_by(Lead.created_at.asc()).limit(200))).scalars().all()

    registry = demo_registry_svc.load_registry()
    sim: Dict[str, int] = {s.niche: s.last_index for s in (await db.execute(select(DemoState))).scalars().all()}
    comp_cache: Dict[tuple, Any] = {}
    seq_counts: Dict[str, int] = {}
    # live SENT counts per lead (sequence step base)
    from sqlalchemy import func as _func
    live_counts: Dict[str, int] = {}
    if leads:
        for lid, cnt in (await db.execute(select(SendLog.lead_id, _func.count(SendLog.id)).where(
                SendLog.campaign_id == camp.id, SendLog.dry_run.is_(False), SendLog.status == "SENT"
            ).group_by(SendLog.lead_id))).all():
            live_counts[lid] = int(cnt or 0)

    pol = await policy_payload(db, tenant)
    rows_out = []
    assignments = []
    rng = random.Random()
    for lead in leads:
        niche = lead_niche(lead)
        pool = pool_for_templates(pool_all, channel, niche)
        seq_needed = live_counts.get(lead.id, 0) + seq_counts.get(lead.id, 0) + 1
        chosen, warn = select_template(pool, mode, anchor=anchor, rng=rng, sequence_step_needed=seq_needed)
        warnings = []
        if warn:
            warnings.append(warn)
        stop_r = await outreach_stop_reason(db, lead)
        if stop_r:
            warnings.append(f"Stopped: {stop_r}")
        if channel == "EMAIL" and pol["email"]["remaining"] <= 0:
            warnings.append("Email daily cap reached")
        if chosen is None:
            rows_out.append({"lead_uid": lead.lead_uid, "name": (lead.raw_columns_json or {}).get("Name") or lead.lead_uid,
                             "niche": niche, "channel": channel, "template_id": None, "template_name": None,
                             "demo_url": "", "competitor_name": None, "competitor_summary": "",
                             "subject": None, "body_preview": "", "warnings": warnings})
            continue
        seq_counts[lead.id] = seq_counts.get(lead.id, 0) + 1
        demo, _used = demo_registry_svc.peek_demo(registry, niche, sim)
        ckey = (niche, str(getattr(lead, "city", None) or ""))
        if ckey not in comp_cache:
            comp_cache[ckey] = await demo_registry_svc.competitor_for_lead(db, lead, registry=registry)
        dvars = demo_registry_svc.demo_variables(demo, comp_cache[ckey])
        row: Dict[str, Any] = dict(lead.raw_columns_json or {})
        row.setdefault("Name", (lead.raw_columns_json or {}).get("Name") or lead.lead_uid)
        row["OpeningLine"] = getattr(lead, "opening_line", None) or ""
        row["Demo_URL"] = lead.demo_url or dvars.get("DEMO_URL") or ""
        for _k, _v in dvars.items():
            if _v:
                row[_k] = _v
        row["DEMO_URL"] = row["Demo_URL"]
        row["NICHE"] = niche
        body_preview = render_template(chosen.body_template, row, chosen.fallback_map or {})
        subject_preview = render_template(chosen.subject or "", row, chosen.fallback_map or {}) if chosen.subject else None
        rows_out.append({
            "lead_uid": lead.lead_uid, "name": row.get("Name"), "niche": niche, "channel": channel,
            "template_id": chosen.id, "template_name": chosen.name,
            "demo_name": dvars.get("DEMO_NAME") or None, "demo_url": row["Demo_URL"],
            "competitor_name": dvars.get("COMPETITOR_NAME") or None,
            "competitor_summary": dvars.get("COMPETITOR_SUMMARY") or "",
            "subject": subject_preview, "body_preview": body_preview[:300], "warnings": warnings,
        })
        assignments.append({
            "lead_uid": lead.lead_uid, "template_id": chosen.id,
            "demo_name": dvars.get("DEMO_NAME") or None, "demo_url": row["Demo_URL"],
            "demo_highlight": dvars.get("DEMO_HIGHLIGHT") or "",
            "competitor_name": dvars.get("COMPETITOR_NAME") or None,
            "competitor_edge": dvars.get("COMPETITOR_EDGE") or "",
            "competitor_summary": dvars.get("COMPETITOR_SUMMARY") or "",
        })
    warnings_all: List[str] = []
    if mode == "weighted":
        for key, total in pool_weight_totals(pool_all).items():
            ch_g, niche_g = key.split("|", 1)
            if ch_g == channel and total != 100:
                warnings_all.append(f"Weighted pool {key} sums to {total}% (must be 100%)")
    interval = await get_send_interval(db, "WHATSAPP" if channel == "WHATSAPP" else "EMAIL")
    target_count = sum(1 for r in rows_out if r.get("template_id") and not any(str(w).startswith("Stopped:") for w in (r.get("warnings") or [])))
    duration = estimate_batch_duration_sec(target_count, interval["min_delay_sec"], interval["max_delay_sec"])
    intervals_all = await get_all_send_intervals(db)
    return {"ok": True, "rotation_mode": mode, "channel": channel, "rows": rows_out,
            "assignments": assignments, "warnings": warnings_all, "count": len(rows_out),
            "target_count": target_count,
            "intervals": intervals_all,
            "active_interval": interval,
            "estimated_batch_duration": duration,
            "estimated_duration_sec": duration["estimated_total_sec"]}

@app.get('/demos/registry')
async def get_demo_registry(db: AsyncSession = Depends(get_db)):
    data = demo_registry_svc.load_registry()
    states = {s.niche: s.last_index for s in (await db.execute(select(DemoState))).scalars().all()}
    return {"registry": data, "demo_state": states, "path": str(demo_registry_svc.REGISTRY_PATH)}

@app.put('/demos/registry')
async def put_demo_registry(payload: Dict[str, Any] = Body(...), _=Depends(require_api_key)):
    try:
        demo_registry_svc.save_registry(payload)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "registry": demo_registry_svc.load_registry()}

@app.get('/demos/registry.xlsx')
async def export_demo_registry(_=Depends(require_api_key)):
    data = demo_registry_svc.load_registry()
    content = demo_registry_svc.build_registry_workbook(data)
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="businesses_and_demos.xlsx"'})

@app.post('/demos/registry/import')
async def import_demo_registry(file: UploadFile = File(...), _=Depends(require_api_key)):
    content = await file.read()
    try:
        data = demo_registry_svc.parse_registry_workbook(content)
        demo_registry_svc.save_registry(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Could not parse registry workbook: {type(e).__name__}: {e}")
    return {"ok": True, "registry": demo_registry_svc.load_registry()}

@app.get('/templates/signature')
async def template_signature_snippets():
    from .services.erster_mond_signature import erster_mond_signature_html, cold_touch_html
    return {"signature_html": erster_mond_signature_html(True), "cold_touch_html": cold_touch_html()}

@app.post('/templates/lint')
@app.post('/api/templates/lint', include_in_schema=False)
async def lint_template_endpoint(payload: LintIn):
    enabled = True if payload.opt_out_footer_enabled is None else bool(payload.opt_out_footer_enabled)
    return lint_template(payload.subject or "", payload.body_template or "",
                         channels=payload.channels, opt_out_enabled=enabled,
                         opt_out_text=settings.opt_out_footer, html=payload.html_body)

@app.get('/sending/policy')
async def sending_policy_endpoint(tenant_id: str | None = None, campaign_id: str | None = None,
                                  template_id: str | None = None, lead_uids: str | None = None, db: AsyncSession = Depends(get_db)):
    tenant = None
    if tenant_id:
        tenant = await db.get(Tenant, tenant_id)
    if campaign_id:
        camp = await db.get(Campaign, campaign_id)
        if not camp: raise HTTPException(404, 'Campaign not found')
        tenant = await db.get(Tenant, camp.tenant_id)
        tpl = await db.get(Template, template_id) if template_id else None
        if template_id and not tpl: raise HTTPException(404, 'Template not found')
        if tpl:
            _uids = [u.strip() for u in (lead_uids or "").split(",") if u.strip()] or None
            return await preflight_payload(db, camp, tpl, tenant, lead_uids=_uids)
        return await policy_payload(db, tenant)
    return await policy_payload(db, tenant)

@app.post('/sending/policy/provider')
async def set_email_provider(payload: EmailProviderIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Runtime provider toggle (Step 1 Advanced). In-memory only - set EMAIL_PROVIDER in .env to persist."""
    provider = (payload.provider or "").strip().lower()
    if provider not in ("gmail_smtp", "resend"):
        raise HTTPException(400, "Unsupported email provider. Supported: gmail_smtp, resend")
    settings.email_provider = provider
    tenant = await db.get(Tenant, payload.tenant_id) if payload.tenant_id else None
    return {"ok": True, "email_provider": provider, "sending_policy": await policy_payload(db, tenant)}


@app.get('/api/gateways/email/config')
async def get_email_gateway_config(_=Depends(require_api_key)):
    return _mask_email_config()


@app.post('/api/gateways/email/config')
async def save_email_gateway_config(payload: EmailConfigIn, _=Depends(require_api_key)):
    method = (payload.method or "gmail_app_password").strip().lower()
    env_path = _env_target_path()
    if method == "mock":
        settings.email_provider = "mock"
        saved = _upsert_env_keys(env_path, {"EMAIL_PROVIDER": "mock"})
        out = _mask_email_config()
        out.update({"saved_to_env": bool(saved.get("ok")), "env_path": str(saved.get("path")), "created_env": bool(saved.get("created"))})
        out["detail"] = "Mock mode saved. Emails will be simulated (no real send)."
        return out

    if method == "resend":
        api_key = _normalize_resend_key(payload.resend_api_key or settings.resend_api_key)
        from_email = _valid_email_address(payload.resend_from_email or settings.resend_from_email, "resend_from_email")
        settings.email_provider = "resend"
        settings.resend_api_key = api_key
        settings.resend_from_email = from_email
        saved = _upsert_env_keys(env_path, {
            "EMAIL_PROVIDER": "resend",
            "RESEND_API_KEY": api_key,
            "RESEND_FROM_EMAIL": from_email,
        })
        out = _mask_email_config()
        out.update({"saved_to_env": bool(saved.get("ok")), "env_path": str(saved.get("path")), "created_env": bool(saved.get("created"))})
        out["detail"] = f"Saved Resend settings for {from_email}."
        return out

    if method not in {"gmail_app_password", "custom_smtp"}:
        raise HTTPException(400, "Unsupported email setup method.")

    if method == "gmail_app_password":
        user = _valid_gmail_address(payload.gmail_user or payload.smtp_user)
        password = _normalize_app_password(payload.gmail_app_password or payload.smtp_password)
        host = "smtp.gmail.com"
        port = 587
    else:
        host = _reject_env_value("smtp_host", (payload.smtp_host or settings.gmail_smtp_host or "")).strip() or "smtp.gmail.com"
        port = _normalize_smtp_port(payload.smtp_port, default=settings.gmail_smtp_port or 587)
        user = _valid_email_address(payload.smtp_user or payload.gmail_user, "smtp_user")
        raw_password = _reject_env_value("smtp_password", payload.smtp_password or payload.gmail_app_password)
        password = (raw_password or settings.gmail_smtp_password or "")
        if not raw_password and not settings.gmail_smtp_password:
            raise HTTPException(400, "SMTP password is required.")
        if raw_password:
            password = raw_password

    settings.email_provider = "gmail_smtp"
    settings.gmail_smtp_host = host
    settings.gmail_smtp_port = port
    settings.gmail_smtp_user = user
    settings.gmail_smtp_password = password
    saved = _upsert_env_keys(env_path, {
        "EMAIL_PROVIDER": "gmail_smtp",
        "GMAIL_SMTP_HOST": host,
        "GMAIL_SMTP_PORT": str(port),
        "GMAIL_SMTP_USER": user,
        "GMAIL_SMTP_PASSWORD": password,
    })
    out = _mask_email_config()
    out.update({"saved_to_env": bool(saved.get("ok")), "env_path": str(saved.get("path")), "created_env": bool(saved.get("created"))})
    out["detail"] = f"Saved SMTP settings for {user} ({host}:{port})."
    return out


@app.post('/api/gateways/email/test')
async def test_email_gateway_config(payload: EmailConfigIn, _=Depends(require_api_key)):
    method = (payload.method or "").strip().lower()
    if not method:
        method = "resend" if (settings.email_provider or "").strip().lower() == "resend" else "gmail_app_password"

    if method == "mock":
        return {"ok": True, "provider": "mock", "detail": "Mock mode selected. No real email will be sent."}

    if method == "resend":
        api_key = _normalize_resend_key(payload.resend_api_key or settings.resend_api_key)
        from_email = _valid_email_address(payload.resend_from_email or settings.resend_from_email, "resend_from_email")
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get("https://api.resend.com/domains", headers={"Authorization": f"Bearer {api_key}"})
            if r.status_code < 300:
                return {"ok": True, "provider": "resend", "detail": f"Resend API key verified. Sender: {from_email}."}
            if r.status_code in (401, 403):
                return {"ok": False, "provider": "resend", "detail": "Resend API key was rejected. Check the key and permissions."}
            return {"ok": False, "provider": "resend", "detail": f"Resend check failed (HTTP {r.status_code}). Key was not verified."}
        except Exception as e:
            return {"ok": False, "provider": "resend", "detail": f"Could not verify Resend key ({type(e).__name__}). Network/DNS issue; key was not sent."}

    if method not in {"gmail_app_password", "custom_smtp"}:
        raise HTTPException(400, "Unsupported email setup method.")

    if method == "gmail_app_password":
        user = _valid_gmail_address((payload.gmail_user or payload.smtp_user or settings.gmail_smtp_user or "").strip())
        raw_password = _reject_env_value("gmail_app_password", payload.gmail_app_password or payload.smtp_password)
        password = re.sub(r"\s+", "", raw_password) if raw_password else (settings.gmail_smtp_password or "")
        if raw_password and len(password) != 16:
            raise HTTPException(400, "Google App Password must be 16 characters (spaces optional).")
        host = "smtp.gmail.com"
        port = 587
    else:
        host = _reject_env_value("smtp_host", (payload.smtp_host or settings.gmail_smtp_host or "smtp.gmail.com")).strip() or "smtp.gmail.com"
        port = _normalize_smtp_port(payload.smtp_port, default=settings.gmail_smtp_port or 587)
        user = _valid_email_address((payload.smtp_user or payload.gmail_user or settings.gmail_smtp_user or "").strip(), "smtp_user")
        raw_password = _reject_env_value("smtp_password", payload.smtp_password or payload.gmail_app_password)
        password = raw_password if raw_password else (settings.gmail_smtp_password or "")

    if not user or not password:
        raise HTTPException(400, "Enter SMTP username and password, or save settings first.")
    result = await test_smtp_handshake(user=user, password=password, host=host, port=port)
    return {
        "ok": bool(result.get("ok")),
        "provider": "gmail_smtp",
        "method": method,
        "detail": str(result.get("detail") or ("SMTP login succeeded." if result.get("ok") else "SMTP check failed.")),
    }


@app.get('/api/gateways/waha/status')
async def get_waha_gateway_status(_=Depends(require_api_key)):
    status = await waha_session_status()
    return {"ok": True, "status": status, "state": (status or {}).get("status")}


@app.post('/api/gateways/waha/session/start')
async def start_waha_gateway_session(request: Request, force_restart: bool = False, _=Depends(require_api_key)):
    provider = (settings.whatsapp_provider or "waha").strip().lower()
    if provider != "waha":
        raise HTTPException(400, "WAHA session controls are available only when WhatsApp provider is WAHA.")
    body: Dict[str, Any] = {}
    try:
        raw = await request.body()
        if raw and raw.strip():
            payload = json.loads(raw)
            if isinstance(payload, dict):
                body = payload
    except Exception:
        body = {}
    force = bool(force_restart or body.get("force_restart"))
    started = await waha_create_session(force_restart=force)
    webhook = await ensure_waha_webhook()
    status = await waha_session_status()
    return {
        "ok": bool(started.get("ok")),
        "started": started,
        "webhook": webhook,
        "status": status,
        "state": (status or {}).get("status"),
        "detail": started.get("detail") or (status or {}).get("detail") or "WAHA session checked.",
    }


@app.get('/api/gateways/waha/qr')
async def get_waha_gateway_qr(force_restart: bool = False, _=Depends(require_api_key)):
    provider = (settings.whatsapp_provider or "waha").strip().lower()
    if provider != "waha":
        raise HTTPException(400, "WAHA QR is available only when WhatsApp provider is WAHA.")
    payload = await _waha_qr_payload(settings.waha_session, auto_start=True, force_restart=force_restart)
    # Always clean JSON for UI; no 502 for expected session/QR states.
    return {
        "ok": bool(payload.get("ok")),
        "qr": payload.get("qr"),
        "status": payload.get("status") or {},
        "state": payload.get("state") or ((payload.get("status") or {}).get("status")),
        "detail": payload.get("detail") or "No QR available.",
        "session": payload.get("session"),
        "started": bool(payload.get("started")),
        "retried": bool(payload.get("retried")),
        "needs_restart": bool(payload.get("needs_restart")),
    }


@app.post('/api/gateways/waha/session/disconnect')
async def disconnect_waha_gateway_session(request: Request, revoke: bool = True, _=Depends(require_api_key)):
    provider = (settings.whatsapp_provider or "waha").strip().lower()
    if provider != "waha":
        raise HTTPException(400, "WAHA session controls are available only when WhatsApp provider is WAHA.")
    body: Dict[str, Any] = {}
    try:
        raw = await request.body()
        if raw and raw.strip():
            payload = json.loads(raw)
            if isinstance(payload, dict):
                body = payload
    except Exception:
        body = {}
    do_revoke = bool(body["revoke"]) if "revoke" in body else bool(revoke)
    result = await waha_disconnect_session(revoke=do_revoke)
    status = await waha_session_status()
    return {
        "ok": bool(result.get("ok")),
        "previous_status": result.get("previous_status"),
        "action_taken": result.get("action_taken"),
        "status": status,
        "state": (status or {}).get("status"),
        "detail": str(result.get("detail") or (status or {}).get("detail") or "Done."),
    }


@app.post('/api/gateways/waha/session/reset')
async def reset_waha_gateway_session(request: Request, _=Depends(require_api_key)):
    provider = (settings.whatsapp_provider or "waha").strip().lower()
    if provider != "waha":
        raise HTTPException(400, "WAHA session controls are available only when WhatsApp provider is WAHA.")
    # Accept empty/{} body safely (no 422).
    try:
        raw = await request.body()
        if raw and raw.strip():
            json.loads(raw)
    except Exception:
        pass
    result = await waha_reset_and_qr()
    status = await waha_session_status()
    return {
        "ok": bool(result.get("ok")),
        "session": result.get("session") or (settings.waha_session or "default"),
        "previous_status": result.get("previous_status"),
        "action_taken": result.get("action_taken"),
        "status": status,
        "state": (status or {}).get("status") or result.get("state"),
        "detail": str(result.get("detail") or "Session reset."),
    }


@app.get('/sending/intervals')
async def get_sending_intervals(db: AsyncSession = Depends(get_db)):
    return {"ok": True, **(await get_all_send_intervals(db))}


@app.post('/sending/intervals')
async def set_sending_intervals(payload: SendIntervalIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Persist runtime send-interval settings (SQLite). Takes effect immediately for new sends."""
    out: Dict[str, Any] = {"ok": True}
    try:
        if payload.email_min_delay_sec is not None or payload.email_max_delay_sec is not None:
            cur = await get_send_interval(db, "EMAIL")
            out["email"] = await set_send_interval(db, "EMAIL",
                                                   int(payload.email_min_delay_sec if payload.email_min_delay_sec is not None else cur["min_delay_sec"]),
                                                   int(payload.email_max_delay_sec if payload.email_max_delay_sec is not None else cur["max_delay_sec"]))
        if payload.whatsapp_min_delay_sec is not None or payload.whatsapp_max_delay_sec is not None:
            cur = await get_send_interval(db, "WHATSAPP")
            out["whatsapp"] = await set_send_interval(db, "WHATSAPP",
                                                      int(payload.whatsapp_min_delay_sec if payload.whatsapp_min_delay_sec is not None else cur["min_delay_sec"]),
                                                      int(payload.whatsapp_max_delay_sec if payload.whatsapp_max_delay_sec is not None else cur["max_delay_sec"]))
    except ValueError as e:
        raise HTTPException(400, str(e))
    all_intervals = await get_all_send_intervals(db)
    out["intervals"] = all_intervals
    return out

# Lead import helpers
def _rows_from_csv(content: bytes) -> List[Dict[str, Any]]:
    text = content.decode('utf-8-sig', errors='ignore')
    return [dict(r) for r in csv.DictReader(io.StringIO(text))]

def _rows_from_xlsx(content: bytes) -> List[Dict[str, Any]]:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows: return []
    headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(rows[0])]
    out = []
    for r in rows[1:]:
        item = {headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))}
        if any(v not in (None, "") for v in item.values()): out.append(item)
    return out

def _sheet_csv_url(url: str) -> str:
    """Convert a public Google Sheet URL/ID into its CSV export URL."""
    import re as _re
    u = str(url or '').strip()
    m = _re.search(r"/spreadsheets/d/([A-Za-z0-9-_]+)", u)
    if m:
        sid = m.group(1)
        gid_m = _re.search(r"[&#?]gid=(\d+)", u)
        gid = gid_m.group(1) if gid_m else '0'
        return f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv&gid={gid}"
    if _re.fullmatch(r"[A-Za-z0-9-_]{30,}", u):
        return f"https://docs.google.com/spreadsheets/d/{u}/export?format=csv&gid=0"
    raise HTTPException(400, "Provide a valid Google Sheet URL or Sheet ID")


async def _import_rows(db: AsyncSession, camp: Campaign, rows: List[Dict[str, Any]], source: str, country_code: str | None = None, upsert: bool = False) -> Dict[str, Any]:
    import httpx as _httpx

    existing = (await db.execute(select(Lead).where(Lead.campaign_id == camp.id))).scalars().all()
    supp = (await db.execute(select(Suppression))).scalars().all()
    supp_phones = {s.normalized_phone for s in supp if s.normalized_phone}
    supp_emails = {s.email for s in supp if s.email}
    existing_phones = {l.normalized_phone for l in existing if l.normalized_phone}
    existing_emails = {l.email for l in existing if l.email}
    by_phone = {l.normalized_phone: l for l in existing if l.normalized_phone}
    by_email = {l.email: l for l in existing if l.email}

    default_cc = (country_code or getattr(camp, 'default_country_code', None) or '+91')
    unique, duplicates = dedupe_rows(rows, default_country_code=default_cc)
    initial_phones = set(existing_phones)
    initial_emails = set(existing_emails)
    cols = []
    for row in unique:
        for k in row.keys():
            if not str(k).startswith('_') and k not in cols:
                cols.append(k)
    camp.column_ownership_json = merge_ownership(camp.column_ownership_json or {}, cols)

    created = 0
    updated = 0
    created_ids: List[str] = []
    lead_uids: List[str] = []
    existing_skipped = 0
    invalid_rows: List[Dict[str, Any]] = []
    skipped_invalid = 0
    skipped_missing_contact = 0
    for row in unique:
        try:
            np = row.get('_normalized_phone')
            ne = row.get('_normalized_email')
            raw_cols = {k: v for k, v in row.items() if not k.startswith('_')}
            raw_phone = find_value(raw_cols, PHONE_KEYS)
            raw_email_val = find_value(raw_cols, EMAIL_KEYS)
            # guard: find_value may stringify None-like values from some sources
            if str(raw_phone).strip().lower() in ('', 'none', 'nan', 'null'): raw_phone = None
            if str(raw_email_val).strip().lower() in ('', 'none', 'nan', 'null'): raw_email_val = None
            # Fault tolerance: invalid phone/email should not kill the whole import.
            if raw_phone and not np:
                skipped_invalid += 1
                invalid_rows.append({"name": (raw_cols.get('Name') or raw_cols.get('name') or ''), "phone": str(raw_phone), "email": (raw_email_val or ''), "reason": "SKIPPED_INVALID_PHONE"})
                continue
            if not np and not ne:
                skipped_missing_contact += 1
                invalid_rows.append({"name": (raw_cols.get('Name') or raw_cols.get('name') or ''), "phone": str(raw_phone or ''), "email": str(raw_email_val or ''), "reason": "MISSING_CONTACT"})
                continue
            in_supp = bool((np and np in supp_phones) or (ne and ne in supp_emails))
            is_existing = bool((np and np in initial_phones) or (ne and ne in initial_emails))
            outreach_fields = find_outreach_fields(row)
            if is_existing and upsert:
                target = (by_phone.get(np) if np else None) or (by_email.get(ne) if ne else None)
                if target is not None:
                    target.raw_phone = str(raw_phone) if raw_phone is not None else target.raw_phone
                    target.normalized_phone = np or target.normalized_phone
                    if country_code or getattr(camp, 'default_country_code', None):
                        target.country_code = country_code or getattr(camp, 'default_country_code', None) or target.country_code
                    if ne:
                        target.email = ne
                    target.raw_columns_json = {**(target.raw_columns_json or {}), **raw_cols}
                    for field in ("demo_url", "observation", "instagram_url", "linkedin_url", "city"):
                        if outreach_fields.get(field):
                            setattr(target, field, outreach_fields[field])
                    if outreach_fields.get("niche"):
                        target.niche = outreach_fields["niche"]
                    tags = parse_tags(find_value(raw_cols, ["tags", "tag", "labels", "label"]))
                    if tags:
                        target.tags_json = tags
                    if in_supp:
                        target.human_lock = True
                        target.status_color = "RED"
                    updated += 1
                    lead_uids.append(target.lead_uid)
                    db.add(Event(lead_id=target.id, event_type='IMPORTED', channel=camp.channel,
                                 payload_json={'source': source, 'updated': True}))
                    continue
            if is_existing:
                existing_skipped += 1
                continue

            lead = Lead(
                campaign_id=camp.id,
                raw_phone=str(raw_phone) if raw_phone is not None else None,
                normalized_phone=np,
                country_code=country_code or getattr(camp, 'default_country_code', None) or '+91',
                email=ne,
                demo_url=outreach_fields["demo_url"],
                observation=outreach_fields["observation"],
                instagram_url=outreach_fields["instagram_url"],
                linkedin_url=outreach_fields["linkedin_url"],
                niche=outreach_fields.get("niche") or "general",
                city=outreach_fields.get("city"),
                tags_json=parse_tags(find_value(raw_cols, ["tags", "tag", "labels", "label"])),
                raw_columns_json=raw_cols,
                status_color='RED' if in_supp else 'NONE',
                human_lock=in_supp,
                owner=getattr(camp, "owner_operator", None) or "Unassigned",
            )
            db.add(lead)
            await db.flush()
            if np:
                existing_phones.add(np)
            if ne:
                existing_emails.add(ne)
            created += 1
            created_ids.append(lead.id)
            lead_uids.append(lead.lead_uid)

            if in_supp:
                db.add(Event(lead_id=lead.id, event_type='SUPPRESSED', channel=camp.channel,
                             payload_json={'source': source, 'error_reason': 'SUPPRESSED: on opt-out list'}))
            else:
                db.add(Event(lead_id=lead.id, event_type='IMPORTED', channel=camp.channel,
                             payload_json={'source': source}))
        except Exception as row_err:
            skipped_invalid += 1
            invalid_rows.append({"name": str((row or {}).get('Name') or (row or {}).get('name') or ''), "phone": str((row or {}).get('Phone') or (row or {}).get('phone') or ''), "reason": f"SKIPPED_ROW_ERROR: {type(row_err).__name__}: {row_err}"})
            continue

    await db.commit()
    schedule_qualification(created_ids)  # Gemini/rules scoring in background; failures never block import
    schedule_opening_lines(created_ids)  # tailored outreach opening lines (Gemini w/ rules fallback)
    summary = await preflight_summary(db, camp.id)
    parts = [f"{created} imported"]
    if updated: parts.append(f"{updated} updated")
    if skipped_invalid: parts.append(f"{skipped_invalid} skipped (invalid/missing contact)")
    if len(duplicates) + existing_skipped: parts.append(f"{len(duplicates) + existing_skipped} duplicates skipped")
    return {
        "ok": True, "campaign_id": camp.id, "source": source,
        "rows_total": len(rows), "imported": created, "updated": updated,
        "lead_uids": lead_uids,
        "duplicates_skipped": len(duplicates) + existing_skipped,
        "duplicate_examples": [find_value(d, PHONE_KEYS) for d in duplicates[:5]],
        "invalid_format_count": skipped_invalid,
        "invalid_rows": invalid_rows[:20],
        "skipped_invalid": skipped_invalid,
        "skipped_missing_contact": skipped_missing_contact,
        "columns": cols,
        "preflight": summary,
        "summary_text": "Completed: " + ", ".join(parts) + ".",
    }


async def preflight_summary(db: AsyncSession, campaign_id: str) -> Dict[str, Any]:
    leads = (await db.execute(select(Lead).where(Lead.campaign_id == campaign_id))).scalars().all()
    supp = (await db.execute(select(Suppression))).scalars().all()
    supp_phones = {s.normalized_phone for s in supp if s.normalized_phone}
    supp_emails = {s.email for s in supp if s.email}
    counts = {"valid_mobile": 0, "invalid_format": 0, "duplicate": 0, "suppressed": 0}
    seen_phones, seen_emails = set(), set()
    issues = []
    for l in leads:
        np = normalize_phone(l.normalized_phone or l.raw_phone)
        ne = normalize_email(l.email)
        if (np and np in supp_phones) or (ne and ne in supp_emails):
            status, reason = "suppressed", "SUPPRESSED: on opt-out list"
        elif (np and np in seen_phones) or (ne and ne in seen_emails):
            status, reason = "duplicate", "DUPLICATE: already in campaign"
        elif not np:
            status, reason = "invalid_format", phone_validation_reason(l.normalized_phone or l.raw_phone)
        else:
            status, reason = "valid_mobile", None
        counts[status] += 1
        if np:
            seen_phones.add(np)
        if ne:
            seen_emails.add(ne)
        if reason:
            issues.append({"lead_uid": l.lead_uid, "name": (l.raw_columns_json or {}).get('Name', ''),
                           "phone": l.raw_phone or l.normalized_phone, "status": status.upper(),
                           "error_reason": reason})
    return {"total_rows": len(leads), "counts": counts, "issues": issues[:20],
            "labels": {"valid_mobile": "Valid Mobile (+91 10-digit)", "invalid_format": "Invalid Format",
                       "duplicate": "Duplicate", "suppressed": "Suppressed"}}


@app.post('/campaigns/{campaign_id}/leads/import')
async def import_leads(campaign_id: str, file: UploadFile = File(...), db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    content = await file.read(); name = (file.filename or '').lower()
    if name.endswith('.csv'):
        rows = _rows_from_csv(content)
    elif name.endswith(('.xlsx', '.xlsm', '.xls')):
        rows = _rows_from_xlsx(content)
    else:
        try: rows = _rows_from_csv(content)
        except Exception: raise HTTPException(400, 'Unsupported file type. Upload .csv or .xlsx')
    summary = await _import_rows(db, camp, rows, file.filename or 'upload')
    if name.endswith(('.xlsx', '.xlsm', '.xls')):
        try:
            data = await build_campaign_workbook(db, camp)
            exports = UPLOAD_DIR / "exports"
            exports.mkdir(parents=True, exist_ok=True)
            fname = f"import-{camp.id[:8]}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}.xlsx"
            (exports / fname).write_bytes(data)
            summary["export_url"] = f"/campaigns/{camp.id}/export.xlsx"
            summary["export_saved_local"] = f"uploads/exports/{fname}"
        except Exception as e:
            summary["export_error"] = f"{type(e).__name__}: {e}"
    return summary


@app.post('/campaigns/{campaign_id}/leads/from-sheet')
async def import_from_sheet(campaign_id: str, payload: SheetImportIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    url = _sheet_csv_url(payload.sheet_url)
    import httpx as _httpx
    try:
        async with _httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            r = await client.get(url)
        if r.status_code >= 300:
            raise HTTPException(400, f"Google Sheet fetch failed (HTTP {r.status_code}). Make sure the sheet is public / Anyone with the link.")
        rows = _rows_from_csv(r.content)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"Could not read Google Sheet: {e}")
    camp.sheet_url = payload.sheet_url.strip()
    return await _import_rows(db, camp, rows, 'google_sheet')


@app.post('/campaigns/{campaign_id}/leads/single')
async def create_single_lead(campaign_id: str, payload: SingleLeadIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Quick single-entry lead with country code + phone. Validates per entry and returns clear invalid reason (no whole-batch failure)."""
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    country_code = (payload.country_code or getattr(camp, 'default_country_code', None) or "+91").strip() or "+91"
    raw_phone = (payload.phone or "").strip()
    reason = None
    if raw_phone.startswith("+"):
        combined_phone = raw_phone
        normalized = normalize_phone(combined_phone, default_country_code=country_code)
        reason = None if normalized else phone_validation_reason(combined_phone, default_country_code=country_code)
    else:
        phone_digits = re.sub(r"\D", "", raw_phone)
        valid, reason = validate_country_phone(country_code, phone_digits)
        combined_phone = ("+" + country_code.lstrip("+") + phone_digits) if (valid and phone_digits) else (raw_phone or "")
        normalized = normalize_phone(combined_phone, default_country_code=country_code) if valid else None
        if not valid:
            reason = reason or phone_validation_reason(("+" + country_code.lstrip("+") + phone_digits) if phone_digits else raw_phone, default_country_code=country_code)
    row = {"Name": payload.name.strip() or "Lead", "Phone": combined_phone,
           "Email": (payload.email or '').strip(), "Objective": (payload.objective or '').strip()}
    summary = await _import_rows(db, camp, [row], 'quick_single_entry', country_code=country_code)
    lead_uid = (summary.get('lead_uids') or [None])[-1]
    lead = None
    if lead_uid:
        lead = (await db.execute(select(Lead).where(Lead.campaign_id == camp.id, Lead.lead_uid == lead_uid).limit(1))).scalar_one_or_none()
    event = None
    # For single-lead UX: keep an explicit INVALID_PHONE event/record when nothing was imported.
    if not lead and not normalized and not normalize_email(payload.email or ""):
        invalid_reason = (summary.get('invalid_rows') or [{}])[0].get('reason') or reason or phone_validation_reason(combined_phone, default_country_code=country_code) or "INVALID_PHONE"
        lead = Lead(
            campaign_id=camp.id,
            raw_phone=combined_phone or None,
            normalized_phone=None,
            country_code=country_code,
            email=normalize_email(payload.email or ""),
            raw_columns_json=row,
            status_color='NONE',
            human_lock=False,
            owner=getattr(camp, "owner_operator", None) or "Unassigned",
        )
        db.add(lead)
        await db.flush()
        ev = Event(lead_id=lead.id, event_type='INVALID_PHONE', channel=camp.channel,
                   payload_json={'source': 'quick_single_entry', 'error_reason': invalid_reason, 'raw_phone': combined_phone, 'delivered': False})
        db.add(ev)
        await db.commit()
        await db.refresh(lead)
        event = {"event_type": ev.event_type, "error_reason": invalid_reason, "payload_json": ev.payload_json, "created_at": ev.created_at.isoformat()}
        reason = invalid_reason
    if lead and event is None:
        events = (await db.execute(select(Event).where(Event.lead_id == lead.id)
                                   .order_by(Event.created_at.desc()).limit(1))).scalars().first()
        if events:
            event = {"event_type": events.event_type, "error_reason": (events.payload_json or {}).get("error_reason"),
                     "payload_json": events.payload_json, "created_at": events.created_at.isoformat()}
    ok = normalized is not None or bool(normalize_email(payload.email or ""))
    if not ok and summary.get('invalid_rows'):
        reason = (summary['invalid_rows'][0] or {}).get('reason') or reason
    status = "VALID_MOBILE" if normalized else ("VALID_EMAIL_ONLY" if ok else "INVALID_PHONE")
    return {"ok": ok, "normalized_phone": normalized,
            "country_code": country_code,
            "validation_status": status,
            "error_reason": None if ok else reason,
            "validation": {"status": status, "reason": None if ok else reason},
            "lead": {"lead_uid": lead.lead_uid, "name": (lead.raw_columns_json or {}).get("Name") if lead else payload.name,
                      "phone": (lead.normalized_phone or lead.raw_phone) if lead else combined_phone,
                      "email": lead.email if lead else payload.email} if lead else None,
            "event": event, "summary": summary}

@app.get('/campaigns/{campaign_id}/preflight')
async def campaign_preflight(campaign_id: str, db: AsyncSession = Depends(get_db)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    summary = await preflight_summary(db, campaign_id)
    intervals = await get_all_send_intervals(db)
    target = int((summary.get('counts') or {}).get('valid_mobile') or 0)
    email_est = estimate_batch_duration_sec(target, intervals['email']['min_delay_sec'], intervals['email']['max_delay_sec'])
    wa_est = estimate_batch_duration_sec(target, intervals['whatsapp']['min_delay_sec'], intervals['whatsapp']['max_delay_sec'])
    summary.update({
        "intervals": intervals,
        "target_count": target,
        "estimated_batch_duration": {"email": email_est, "whatsapp": wa_est},
        "estimated_duration_sec": email_est["estimated_total_sec"],
    })
    return summary


@app.get('/campaigns/{campaign_id}/tracking')
async def campaign_tracking(campaign_id: str, db: AsyncSession = Depends(get_db)):
    """Per-lead live status with explicit failure reasons and sheet row colors."""
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    leads = (await db.execute(select(Lead).where(Lead.campaign_id == campaign_id)
                              .order_by(Lead.created_at.desc()))).scalars().all()
    lead_ids = [l.id for l in leads]
    last_events: Dict[str, Event] = {}
    if lead_ids:
        evs = (await db.execute(select(Event).where(Event.lead_id.in_(lead_ids))
                                .order_by(Event.created_at.asc()))).scalars().all()
        for e in evs:
            last_events[e.lead_id] = e
    last_logs: Dict[str, SendLog] = {}
    if lead_ids:
        logs = (await db.execute(select(SendLog).where(SendLog.lead_id.in_(lead_ids))
                                 .order_by(SendLog.created_at.asc()))).scalars().all()
        for sl in logs:
            last_logs[sl.lead_id] = sl
    out = []
    for l in leads:
        e = last_events.get(l.id)
        pj = e.payload_json or {} if e else {}
        event_type = e.event_type if e else 'PENDING'
        err = pj.get('error_reason')
        if not err:
            err = {
                'DRY_RUN': 'DRY_RUN: Simulation only — no network send',
                'MOCK_SENT': 'MOCK_SENT: Mock send only — no real delivery',
                'SENT': 'SENT: message delivered via gateway',
                'DELIVERED': 'DELIVERED: delivery confirmed',
                'REPLIED': 'REPLIED: customer responded',
            }.get(event_type, f"{event_type}: no explicit reason")
        color = l.status_color or 'NONE'
        if event_type in {'FAILED', 'INVALID_PHONE', 'NOT_ON_WHATSAPP'} or color == 'RED':
            row_color = '#f4cccc'
        elif event_type in {'DRY_RUN', 'MOCK_SENT'} or color == 'YELLOW':
            row_color = '#fff2cc'
        elif event_type in {'SENT', 'DELIVERED', 'REPLIED'} or color == 'GREEN':
            row_color = '#d9ead3'
        else:
            row_color = ''
        cols = l.raw_columns_json or {}
        out.append({
            "lead_uid": l.lead_uid, "name": cols.get('Name') or cols.get('name') or '(no name)',
            "phone": l.normalized_phone or l.raw_phone, "email": l.email,
            "objective": cols.get('Objective') or '',
            "status_color": color, "human_lock": l.human_lock,
            "event_type": event_type, "error_reason": err,
            "template_id": last_logs[l.id].template_id if l.id in last_logs else None,
            "template_name": last_logs[l.id].template_name if l.id in last_logs else None,
            "demo_url": last_logs[l.id].demo_url if l.id in last_logs else "",
            "competitor_name": last_logs[l.id].competitor_name if l.id in last_logs else None,
            "row_color": row_color,
            "created_at": l.created_at.isoformat() if l.created_at else None,
            "last_event_at": e.created_at.isoformat() if e else None,
        })
    return {"ok": True, "campaign_id": campaign_id, "rows": out, "counts": {
        "total": len(out),
        "sent": sum(1 for r in out if r['event_type'] == 'SENT'),
        "delivered": sum(1 for r in out if r['event_type'] == 'DELIVERED'),
        "dry_run": sum(1 for r in out if r['event_type'] == 'DRY_RUN'),
        "mock_sent": sum(1 for r in out if r['event_type'] == 'MOCK_SENT'),
        "failed": sum(1 for r in out if r['event_type'] == 'FAILED'),
        "invalid_phone": sum(1 for r in out if r['event_type'] == 'INVALID_PHONE'),
        "not_on_whatsapp": sum(1 for r in out if r['event_type'] == 'NOT_ON_WHATSAPP'),
    }}


@app.get('/campaigns/{campaign_id}/leads')
async def list_leads(campaign_id: str, status_color: str | None = None, tier: str | None = None,
                     owner: str | None = None, needs_intervention: bool | None = None,
                     min_score: int | None = None, max_score: int | None = None,
                     tag: str | None = None, niche: str | None = None, city: str | None = None,
                     sort: str = "created", db: AsyncSession = Depends(get_db)):
    q = select(Lead).where(Lead.campaign_id == campaign_id)
    if status_color: q = q.where(Lead.status_color == status_color.upper())
    if tier: q = q.where(Lead.tier == tier.upper())
    if owner: q = q.where(Lead.owner == owner)
    if needs_intervention is not None: q = q.where(Lead.needs_intervention.is_(needs_intervention))
    if sort == "priority":
        q = q.order_by(Lead.needs_intervention.desc(), Lead.score.desc(), Lead.created_at.desc())
    else:
        q = q.order_by(Lead.created_at.desc())
    leads = (await db.execute(q)).scalars().all()
    filters = dict(min_score=min_score, max_score=max_score, tag=tag, niche=niche, city=city)
    if has_filters(**filters):
        leads = filter_leads(leads, **filters)
    return leads

def _validate_operator(owner: str) -> str:
    if owner not in OPERATOR_NAMES:
        raise HTTPException(400, f"owner must be one of: {', '.join(OPERATOR_NAMES)}")
    return owner

@app.patch('/leads/{lead_uid}/lock')
async def set_lead_lock(lead_uid: str, payload: LockIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    if payload.owner is not None:
        lead.owner = _validate_operator(payload.owner)
    lead.human_lock = payload.human_lock
    if payload.status_color: lead.status_color = payload.status_color.upper()
    lead.last_event_at = datetime.now(timezone.utc)
    db.add(Event(lead_id=lead.id, event_type='HUMAN_LOCK', payload_json={"human_lock": payload.human_lock, "status_color": lead.status_color, "note": payload.note, "owner": lead.owner}))
    await db.commit(); return {"ok": True, "lead_uid": lead.lead_uid, "human_lock": lead.human_lock, "status_color": lead.status_color, "owner": lead.owner}

@app.patch('/leads/{lead_uid}/owner')
async def set_lead_owner(lead_uid: str, payload: OwnerIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    lead.owner = _validate_operator(payload.owner)
    await db.commit(); await db.refresh(lead); return lead

@app.post('/leads/{lead_uid}/takeover')
async def takeover_lead(lead_uid: str, payload: OwnerIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    """Human takes over: pause bot follow-ups for this lead + resolve its open alerts."""
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    owner = _validate_operator(payload.owner)
    if owner == "Unassigned":
        raise HTTPException(400, 'Choose Tamesh or Pratham to take over a lead')
    now = datetime.now(timezone.utc)
    lead.owner = owner
    lead.human_lock = True
    lead.intervention_handled_at = now
    lead.last_event_at = now
    open_alerts = (await db.execute(select(Alert).where(Alert.lead_id == lead.id, Alert.status == "OPEN"))).scalars().all()
    for a in open_alerts:
        a.status = "RESOLVED"; a.resolved_at = now; a.assigned_owner = owner
    db.add(Event(lead_id=lead.id, event_type='HUMAN_LOCK',
                 payload_json={"human_lock": True, "takeover": True, "owner": owner, "resolved_alerts": len(open_alerts)}))
    await db.commit(); await db.refresh(lead)
    return {"ok": True, "lead_uid": lead.lead_uid, "owner": lead.owner, "human_lock": True,
            "intervention_handled_at": lead.intervention_handled_at.isoformat() if lead.intervention_handled_at else None,
            "resolved_alerts": len(open_alerts)}

@app.get('/alerts')
async def list_alerts(status: str = "OPEN", limit: int = 50, db: AsyncSession = Depends(get_db)):
    q = select(Alert).order_by(Alert.created_at.desc()).limit(max(1, min(limit, 200)))
    if status: q = q.where(Alert.status == status.upper())
    return (await db.execute(q)).scalars().all()

@app.post('/alerts/{alert_id}/ack')
async def ack_alert(alert_id: str, payload: AlertAckIn | None = None, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    row = await db.get(Alert, alert_id)
    if not row: raise HTTPException(404, 'Alert not found')
    if row.status != "RESOLVED":
        row.status = "ACKED"
        row.acked_at = datetime.now(timezone.utc)
        row.acked_by = _validate_operator(payload.owner) if payload and payload.owner else row.acked_by
    await db.commit(); await db.refresh(row); return row

@app.post('/campaigns/{campaign_id}/leads/rescore')
async def rescore_leads(campaign_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    ids = [l.id for l in (await db.execute(select(Lead).where(Lead.campaign_id == camp.id))).scalars().all()]
    schedule_qualification(ids)
    return {"ok": True, "scheduled": len(ids), "campaign_id": camp.id}

@app.get('/campaigns/{campaign_id}/export.xlsx')
async def export_campaign_excel(campaign_id: str, save_local: bool = False, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    data = await build_campaign_workbook(db, camp)
    fname = f"labha-{camp.id[:8]}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}.xlsx"
    if save_local:
        exports = UPLOAD_DIR / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        (exports / f"latest-{camp.id[:8]}.xlsx").write_bytes(data)
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})

@app.get('/campaigns/{campaign_id}/export.csv')
async def export_campaign_csv(campaign_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    data = await build_campaign_csv(db, camp)
    fname = f"labha-{camp.id[:8]}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}.csv"
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})

# --- Multi-Channel Free Outreach Queue ---
OUTREACH_CHANNELS = {"EMAIL", "WHATSAPP", "INSTAGRAM", "LINKEDIN", "CALL"}
CALL_OUTCOMES = {"No Answer", "Callback", "Interested", "Not Interested"}

@app.get('/campaigns/{campaign_id}/outreach-queue')
async def outreach_queue(campaign_id: str, tier: str | None = None, q: str | None = None,
                         only_pending: bool = False, email_template_id: str | None = None,
                         whatsapp_template_id: str | None = None, min_score: int | None = None,
                         max_score: int | None = None, tag: str | None = None,
                         niche: str | None = None, city: str | None = None,
                         db: AsyncSession = Depends(get_db)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    email_tpl = await db.get(Template, email_template_id) if email_template_id else None
    if email_template_id and not email_tpl: raise HTTPException(404, 'Email template not found')
    wa_tpl = await db.get(Template, whatsapp_template_id) if whatsapp_template_id else None
    if whatsapp_template_id and not wa_tpl: raise HTTPException(404, 'WhatsApp template not found')
    query = (select(Lead).where(Lead.campaign_id == camp.id)
             .order_by(Lead.needs_intervention.desc(), Lead.score.desc(), Lead.created_at.desc()).limit(200))
    if tier: query = query.where(Lead.tier == tier.upper())
    leads = (await db.execute(query)).scalars().all()
    extra = dict(min_score=min_score, max_score=max_score, tag=tag, niche=niche, city=city)
    if has_filters(**extra):
        leads = filter_leads(leads, **extra)
    if q:
        term = q.strip().lower()
        def _hit(l: Lead) -> bool:
            cols = l.raw_columns_json or {}
            hay = " ".join([str(cols.get("Name") or cols.get("name") or cols.get("Company") or ""),
                            l.normalized_phone or "", l.email or "", l.observation or ""]).lower()
            return term in hay
        leads = [l for l in leads if _hit(l)]
    touch_rows = (await db.execute(select(OutreachTouch).where(
        OutreachTouch.lead_id.in_([l.id for l in leads])))).scalars().all() if leads else []
    touches_by_lead: Dict[str, Dict[str, Any]] = {}
    for t in touch_rows:
        touches_by_lead.setdefault(t.lead_id, {})[t.channel] = {
            "status": t.status, "outcome": t.outcome, "message_text": t.message_text,
            "sent_at": t.sent_at.isoformat() if t.sent_at else None}
    _registry = demo_registry_svc.load_registry()
    _sim: Dict[str, int] = {s.niche: s.last_index for s in (await db.execute(select(DemoState))).scalars().all()}
    _comp_cache: Dict[tuple, Any] = {}
    items = []
    for lead in leads:
        touches = touches_by_lead.get(lead.id, {})
        if only_pending and any(v.get("status") in ("SENT", "DONE") for v in touches.values()):
            continue
        _demo, _used = demo_registry_svc.peek_demo(_registry, lead_niche(lead), _sim)
        _ckey = (lead_niche(lead), str(getattr(lead, "city", None) or ""))
        if _ckey not in _comp_cache:
            _comp_cache[_ckey] = await demo_registry_svc.competitor_for_lead(db, lead, registry=_registry, use_gemini=False)
        _dvars = demo_registry_svc.demo_variables(_demo, _comp_cache[_ckey])
        items.append({
            "lead": lead,
            "stop_reason": await outreach_stop_reason(db, lead),
            "touches": touches,
            "demo_name": _dvars.get("DEMO_NAME") or None,
            "demo_url": lead.demo_url or _dvars.get("DEMO_URL") or "",
            "competitor_name": _dvars.get("COMPETITOR_NAME") or None,
            "messages": build_channel_messages(lead, email_tpl, wa_tpl, demo_vars=_dvars),
        })
    return {"ok": True, "campaign_id": camp.id, "count": len(items), "items": items}

@app.post('/campaigns/{campaign_id}/outreach/generate')
async def generate_outreach_openings(campaign_id: str, payload: OpeningLineIn | None = None,
                                     db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    ids = [l.id for l in (await db.execute(select(Lead).where(Lead.campaign_id == camp.id))).scalars().all()]
    schedule_opening_lines(ids, force=bool(payload and payload.regenerate))
    return {"ok": True, "scheduled": len(ids), "regenerate": bool(payload and payload.regenerate)}

@app.post('/leads/{lead_uid}/outreach/opening-line')
async def set_lead_opening_line(lead_uid: str, payload: OpeningLineIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    if payload.opening_line is not None:
        lead.opening_line = payload.opening_line.strip()[:600] or None
        lead.opening_line_source = "manual" if lead.opening_line else None
        lead.opening_generated_at = datetime.now(timezone.utc) if lead.opening_line else None
    else:
        await generate_opening_lines(db, [lead], force=True)
    await db.commit(); await db.refresh(lead)
    return {"ok": True, "lead_uid": lead.lead_uid, "opening_line": lead.opening_line,
            "opening_line_source": lead.opening_line_source}

@app.post('/leads/{lead_uid}/outreach/touch')
async def record_outreach_touch(lead_uid: str, payload: TouchIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    channel = (payload.channel or "").strip().upper()
    if channel not in OUTREACH_CHANNELS:
        raise HTTPException(400, f"channel must be one of: {', '.join(sorted(OUTREACH_CHANNELS))}")
    if payload.outcome is not None and channel == "CALL" and payload.outcome not in CALL_OUTCOMES:
        raise HTTPException(400, f"outcome must be one of: {', '.join(sorted(CALL_OUTCOMES))}")
    stop_reason = await outreach_stop_reason(db, lead)
    recording_outcome_only = bool(payload.outcome) and payload.sent is None and not payload.status
    if stop_reason and not recording_outcome_only:
        raise HTTPException(409, f"Outreach stopped for this lead ({stop_reason}) — no further touches")
    touch = (await db.execute(select(OutreachTouch).where(
        OutreachTouch.lead_id == lead.id, OutreachTouch.channel == channel))).scalar_one_or_none()
    if touch is None:
        touch = OutreachTouch(lead_id=lead.id, channel=channel, status="PENDING")
        db.add(touch); await db.flush()
    now = datetime.now(timezone.utc)
    if payload.sent is not None:
        touch.status = "SENT" if payload.sent else "PENDING"
        touch.sent_at = now if payload.sent else None
    elif payload.status:
        st = payload.status.strip().upper()
        if st not in ("PENDING", "QUEUED", "SENT", "DONE", "CANCELLED", "FAILED"):
            raise HTTPException(400, 'Invalid touch status')
        touch.status = st
        if st in ("SENT", "DONE") and not touch.sent_at:
            touch.sent_at = now
    if payload.message_text is not None:
        touch.message_text = payload.message_text[:4000]
    if payload.outcome is not None:
        touch.outcome = payload.outcome
    await db.flush()
    if channel == "CALL" and payload.outcome == "Interested":
        lead.needs_intervention = True
        _cols = lead.raw_columns_json or {}
        _nm = _cols.get("Name") or _cols.get("name") or lead.lead_uid
        await create_alert(db, alert_type="REPLY_POSITIVE", dedupe_key=f"call_interested:{touch.id}",
                           title=f"Call interested: {_nm}",
                           detail=f"Outcome Interested on call. {lead.suggested_next_action or 'Follow up personally.'}",
                           lead_id=lead.id, campaign_id=lead.campaign_id,
                           owner=lead.owner if lead.owner != "Unassigned" else None)
        await stop_all_touches(db, lead, "call_interested")
    elif channel == "CALL" and payload.outcome == "Not Interested":
        await stop_all_touches(db, lead, "call_not_interested")
    db.add(Event(lead_id=lead.id, event_type="OUTREACH_SENT" if touch.status in ("SENT", "DONE") else "OUTREACH_UPDATED",
                 channel=channel, payload_json={"channel": channel, "status": touch.status, "outcome": touch.outcome}))
    await db.commit(); await db.refresh(touch)
    return {"ok": True, "lead_uid": lead.lead_uid, "channel": channel, "status": touch.status,
            "outcome": touch.outcome, "sent_at": touch.sent_at.isoformat() if touch.sent_at else None,
            "stop_reason": await outreach_stop_reason(db, lead)}

@app.post('/leads/{lead_uid}/outreach/stop')
async def stop_lead_outreach(lead_uid: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    await stop_all_touches(db, lead, "manual_stop", mark_dnc=True, suppress=True)
    await db.commit(); await db.refresh(lead)
    return {"ok": True, "lead_uid": lead.lead_uid, "tier": lead.tier,
            "stop_reason": lead.outreach_stop_reason,
            "outreach_stopped_at": lead.outreach_stopped_at.isoformat() if lead.outreach_stopped_at else None}

# Send / reply / tracking
_SEND_JOBS: Dict[str, Any] = {}

async def _run_send_job(job_id: str, campaign_id: str, tenant_id: str, template_id: str,
                        lead_ids: List[str], force: bool, check_whatsapp: bool, override_daily_cap: bool,
                        pool_template_ids: list | None = None, rotation_mode: str = "single",
                        assignments: Dict[str, Any] | None = None):
    """Background paced live send (randomized X-Y delay between messages; never burst)."""
    job = _SEND_JOBS[job_id]
    try:
        async with SessionLocal() as db:
            camp = await db.get(Campaign, campaign_id)
            tenant = await db.get(Tenant, tenant_id)
            template = await db.get(Template, template_id)
            rows = (await db.execute(select(Lead).where(Lead.id.in_(lead_ids)))).scalars().all() if lead_ids else []
            by_id = {l.id: l for l in rows}
            leads = [by_id[i] for i in lead_ids if i in by_id]
            if pool_template_ids:
                pool = (await db.execute(select(Template).where(
                    Template.id.in_(pool_template_ids), Template.campaign_id == camp.id,
                    Template.deleted_at.is_(None)))).scalars().all()
            elif rotation_mode != "single":
                pool = (await db.execute(select(Template).where(
                    Template.campaign_id == camp.id, Template.deleted_at.is_(None)))).scalars().all()
            else:
                pool = None
            result = await dispatch_campaign(db, camp, tenant, template, leads, dry_run=False,
                                             force=force, check_whatsapp=check_whatsapp,
                                             override_daily_cap=override_daily_cap, commit_each_send=True,
                                             pool_templates=pool, rotation_mode=rotation_mode,
                                             assignments=assignments, progress=job)
            report = await compute_leakage(db, campaign_id)
            result.update({"dry_run_effective": False, "campaign_id": campaign_id,
                           "template_id": template_id, "job_id": job_id,
                           "leak_counters": {
                               "failed_count": report["lead_leakage"]["failed_count"],
                               "invalid_phone_count": report["lead_leakage"]["invalid_phone_count"],
                               "not_on_whatsapp_count": report["lead_leakage"]["not_on_whatsapp_count"],
                               "unreached_failed_send_leaks": report["lead_leakage"]["unreached_failed_send_leaks"],
                           }})
            job.update({"status": "done", "result": result, "next_delay_sec": None, "next_send_at": None, "waiting": False})
    except Exception as e:
        job.update({"status": "failed", "error": f"{type(e).__name__}: {e}", "next_delay_sec": None, "next_send_at": None, "waiting": False})

@app.get('/send/jobs/{job_id}')
async def get_send_job(job_id: str):
    job = _SEND_JOBS.get(job_id)
    if not job: raise HTTPException(404, 'Send job not found')
    return job

@app.post('/campaigns/{campaign_id}/send')
async def send_campaign(campaign_id: str, payload: SendIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    tenant = await db.get(Tenant, camp.tenant_id)
    anchor_id = payload.template_id or ((payload.template_ids or [None])[0])
    if not anchor_id: raise HTTPException(400, 'template_id is required')
    template = await db.get(Template, anchor_id)
    if not template or template.campaign_id != campaign_id or template.deleted_at is not None: raise HTTPException(404, 'Template not found for this campaign')
    rotation_mode = (payload.rotation_mode or (camp.config_json or {}).get("rotation_mode") or "single").lower()
    if rotation_mode not in ROTATION_MODES:
        raise HTTPException(400, f"rotation_mode must be one of: {', '.join(ROTATION_MODES)}")
    pool_templates = None
    if payload.template_ids:
        pool_templates = (await db.execute(select(Template).where(
            Template.id.in_(payload.template_ids), Template.campaign_id == camp.id,
            Template.deleted_at.is_(None)))).scalars().all()
    elif rotation_mode != "single":
        pool_templates = (await db.execute(select(Template).where(
            Template.campaign_id == camp.id, Template.deleted_at.is_(None)))).scalars().all()
    assignments_map = {str(a.get("lead_uid")): a for a in (payload.assignments or []) if isinstance(a, dict) and a.get("lead_uid")}
    dry_run = payload.dry_run
    if payload.dry_run is False and payload.confirm is not True:
        dry_run = True
    _lq = select(Lead).where(Lead.campaign_id == campaign_id)
    if payload.lead_uids:
        _lq = _lq.where(Lead.lead_uid.in_(list(payload.lead_uids)))
    leads = (await db.execute(_lq.order_by(Lead.created_at.asc()).limit(payload.limit))).scalars().all()
    _filters = dict(tier=payload.tier, min_score=payload.min_score, max_score=payload.max_score,
                    tag=payload.tag, niche=payload.niche, city=payload.city)
    if has_filters(**_filters):
        leads = filter_leads(leads, **_filters)
    paced_live = (template.channel in {"EMAIL", "WHATSAPP"} and not dry_run)
    if paced_live:
        job_id = uuid.uuid4().hex
        interval = await get_send_interval(db, "WHATSAPP" if template.channel == "WHATSAPP" else "EMAIL")
        _SEND_JOBS[job_id] = {"job_id": job_id, "status": "running", "campaign_id": campaign_id,
                              "template_id": anchor_id, "channel": template.channel,
                              "min_delay_sec": interval["min_delay_sec"], "max_delay_sec": interval["max_delay_sec"],
                              "sent_live": 0, "total": len(leads)}
        asyncio.create_task(_run_send_job(job_id, campaign_id, camp.tenant_id, anchor_id,
                                          [l.id for l in leads], payload.force, payload.check_whatsapp,
                                          payload.override_daily_cap,
                                          pool_template_ids=payload.template_ids,
                                          rotation_mode=rotation_mode, assignments=assignments_map or None))
        return {"ok": True, "job_id": job_id, "status": "running", "background": True,
                "dry_run_effective": False, "campaign_id": campaign_id, "template_id": anchor_id,
                "send_interval": interval}
    result = await dispatch_campaign(db, camp, tenant, template, leads, dry_run=dry_run,
                                     force=payload.force, check_whatsapp=payload.check_whatsapp,
                                     override_daily_cap=payload.override_daily_cap,
                                     pool_templates=pool_templates, rotation_mode=rotation_mode,
                                     assignments=assignments_map or None)
    result.update({"dry_run_effective": dry_run, "campaign_id": campaign_id, "template_id": anchor_id,
                   "rotation_mode": rotation_mode})
    report = await compute_leakage(db, campaign_id)
    result["leak_counters"] = {
        "failed_count": report["lead_leakage"]["failed_count"],
        "invalid_phone_count": report["lead_leakage"]["invalid_phone_count"],
        "not_on_whatsapp_count": report["lead_leakage"]["not_on_whatsapp_count"],
        "unreached_failed_send_leaks": report["lead_leakage"]["unreached_failed_send_leaks"],
    }
    return result

@app.post('/webhooks/waha')
async def waha_webhook(request: Request, k: str | None = None, db: AsyncSession = Depends(get_db)):
    """Inbound WAHA webhook: replies, delivery/read receipts, session status.

    Every event is stored raw in inbound_events first; replies then run the
    normal record_reply path (intent, tier rescore, intervention alerts).
    """
    secret = (settings.waha_webhook_secret or "").strip()
    if secret:
        provided = request.headers.get("x-labha-webhook-secret") or k or ""
        if not hmac.compare_digest(provided, secret):
            raise HTTPException(403, 'Invalid webhook secret')
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(400, 'Invalid JSON payload')
    if not isinstance(data, dict):
        raise HTTPException(400, 'Invalid webhook payload')
    event = str(data.get("event") or "")
    inner = data.get("payload") or {}
    if not isinstance(inner, dict):
        inner = {}

    async def match_lead(chat_id) -> Lead | None:
        digits = re.sub(r"\D", "", str(chat_id or "").split("@")[0])
        if not digits:
            return None
        normalized = normalize_phone(digits)
        rows = []
        if normalized:
            rows = (await db.execute(select(Lead).where(Lead.normalized_phone == normalized))).scalars().all()
        if not rows and len(digits) >= 10:
            rows = (await db.execute(select(Lead).where(Lead.normalized_phone.like(f"%{digits[-10:]}")))).scalars().all()
        if not rows:
            return None
        rows.sort(key=lambda l: (l.last_event_at or l.created_at), reverse=True)
        return rows[0]

    def provider_id(raw) -> str | None:
        if isinstance(raw, dict):
            raw = raw.get("id") or raw.get("_serialized")
        return str(raw)[:200] if raw else None

    now = datetime.now(timezone.utc)
    if event == "message":
        if inner.get("fromMe"):
            return {"ok": True, "ignored": "fromMe"}
        text = inner.get("body") or inner.get("text") or ("[media message]" if inner.get("hasMedia") else "")
        lead = await match_lead(inner.get("chatId") or inner.get("from") or "")
        db.add(InboundEvent(
            lead_id=lead.id if lead else None, campaign_id=lead.campaign_id if lead else None,
            channel="WHATSAPP", provider_event_id=provider_id(inner.get("id")),
            event_kind="message", body_text=str(text)[:4000], intent=detect_intent(str(text)), raw_json=data))
        await db.flush()
        if not lead:
            await db.commit()
            return {"ok": True, "matched": False}
        result = await record_reply(db, lead, str(text), "WHATSAPP")
        schedule_qualification([lead.id], contexts={lead.lead_uid: str(text)})
        return {"ok": True, "matched": True, **result}

    if event == "message.ack":
        ack = inner.get("ack")
        lead = await match_lead(inner.get("chatId") or inner.get("from") or "")
        status = "READ" if ack == 3 else "DELIVERED" if ack == 2 else "FAILED"
        db.add(InboundEvent(
            lead_id=lead.id if lead else None, campaign_id=lead.campaign_id if lead else None,
            channel="WHATSAPP", provider_event_id=provider_id(inner.get("id")),
            event_kind="ack", body_text=f"ack={ack}", raw_json=data))
        if lead:
            db.add(Event(lead_id=lead.id, event_type=status, channel="WHATSAPP",
                         payload_json={"ack": ack,
                                       "error_reason": None if status in ("DELIVERED", "READ") else f"FAILED: WAHA ack={ack}"}))
            lead.last_event_at = now
            await db.flush()
            if status == "FAILED":
                await maybe_delivery_failure_alert(db, lead)
        await db.commit()
        return {"ok": True, "status": status, "lead_uid": lead.lead_uid if lead else None}

    if event in ("session.status", "session"):
        st = str(inner.get("status") or data.get("status") or "")
        db.add(InboundEvent(channel="WHATSAPP", event_kind="session", body_text=st, raw_json=data))
        if st and st.upper() not in ("WORKING", "CONNECTED"):
            await create_alert(db, alert_type="WAHA_DOWN",
                               dedupe_key=f"waha_down:{now.date().isoformat()}:{now.hour}",
                               title="WhatsApp gateway is down",
                               detail=f"WAHA session status: {st}", severity="high")
        elif st:
            open_rows = (await db.execute(select(Alert).where(
                Alert.alert_type == "WAHA_DOWN", Alert.status == "OPEN"))).scalars().all()
            for a in open_rows:
                a.status = "RESOLVED"; a.resolved_at = now
        await db.commit()
        return {"ok": True, "status": st}

    return {"ok": True, "ignored": event}

@app.post('/webhooks/reply')
async def webhook_reply(payload: ReplyIn, db: AsyncSession = Depends(get_db)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == payload.lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    result = await record_reply(db, lead, payload.message, payload.channel)
    return {"ok": True, **result}

@app.get('/t/{lead_uid}/{link_id}')
async def track_click(lead_uid: str, link_id: str, url: str = Query(...), db: AsyncSession = Depends(get_db)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if lead:
        db.add(Event(lead_id=lead.id, event_type='CLICKED', channel=None, payload_json={'link_id': link_id, 'url': url}))
        lead.last_event_at = datetime.now(timezone.utc); await db.commit()
    return RedirectResponse(url=url, status_code=302)

@app.post('/webhooks/delivery')
async def webhook_delivery(payload: DeliveryIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == payload.lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    status = payload.status.upper()
    if status not in {'DELIVERED', 'FAILED', 'NOT_ON_WHATSAPP'}:
        raise HTTPException(400, 'status must be DELIVERED, FAILED or NOT_ON_WHATSAPP')
    db.add(Event(lead_id=lead.id, event_type=status, channel=payload.channel.upper(),
                 payload_json={'error_reason': None if status == 'DELIVERED' else f'{status}: {payload.detail or ""}',
                               'detail': payload.detail}))
    lead.last_event_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True, "lead_uid": payload.lead_uid, "event_type": status}


# Suppression
@app.post('/suppression')
async def add_suppression(payload: SuppressionIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    phone = normalize_phone(payload.phone) if payload.phone else None
    email = normalize_email(payload.email) if payload.email else None
    if not phone and not email: raise HTTPException(400, 'phone or email required')
    if phone:
        exists = (await db.execute(select(Suppression).where(Suppression.normalized_phone == phone))).scalar_one_or_none()
        if not exists: db.add(Suppression(normalized_phone=phone, reason=payload.reason))
    if email:
        exists = (await db.execute(select(Suppression).where(Suppression.email == email))).scalar_one_or_none()
        if not exists: db.add(Suppression(email=email, reason=payload.reason))
    await db.commit(); return {"ok": True, "phone": phone, "email": email}

@app.get('/suppression')
async def list_suppression(db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(Suppression).order_by(Suppression.created_at.desc()))).scalars().all()

# Reports
@app.get('/campaigns/{campaign_id}/leakage-report')
async def leakage_report(campaign_id: str, format: str = Query('json', pattern='^(json|markdown)$'), db: AsyncSession = Depends(get_db)):
    try: report = await compute_leakage(db, campaign_id)
    except ValueError as e: raise HTTPException(404, str(e))
    if format == 'markdown': return PlainTextResponse(leakage_markdown(report), media_type='text/markdown')
    return report

@app.get('/campaigns/{campaign_id}/events')
async def list_events(campaign_id: str, db: AsyncSession = Depends(get_db)):
    lead_ids = (await db.execute(select(Lead.id).where(Lead.campaign_id == campaign_id))).scalars().all()
    if not lead_ids: return []
    return (await db.execute(select(Event).where(Event.lead_id.in_(lead_ids)).order_by(Event.created_at.desc()).limit(500))).scalars().all()

# --- Module 1: Testing sandbox (strictly allowlisted 1-2 manual contacts) ---
async def _approved_test_contacts(db: AsyncSession) -> List[Dict[str, str]]:
    manual = await get_module1_allowlist(db)
    if manual:
        return manual
    # legacy env fallback (kept for old installs; no secrets exposed)
    out = []
    for name, phone in ((settings.test_contact_1_name, settings.test_contact_1_phone), (settings.test_contact_2_name, settings.test_contact_2_phone)):
        n = normalize_phone(phone)
        if n:
            out.append({"id": hashlib.sha256(n.encode()).hexdigest()[:12], "name": name or "Test Lead", "phone": n, "email": ""})
    return out


async def _approved_test_numbers(db: AsyncSession) -> dict[str, str]:
    return {c["phone"]: c["name"] for c in await _approved_test_contacts(db) if c.get("phone")}


class TestAllowlistIn(BaseModel):
    contacts: List[Dict[str, Any]] = Field(default_factory=list)


@app.get('/api/test/contacts')
async def test_contacts(db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    contacts = await _approved_test_contacts(db)
    return {"ok": True, "contacts": contacts}


@app.get('/test/allowlist')
@app.get('/api/test/allowlist')
async def get_test_allowlist(db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    return {"ok": True, "contacts": await _approved_test_contacts(db)}


@app.put('/test/allowlist')
@app.put('/api/test/allowlist')
async def put_test_allowlist(payload: TestAllowlistIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    try:
        contacts = await set_module1_allowlist(db, payload.contacts)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "contacts": contacts}


@app.delete('/test/allowlist/{contact_id}')
@app.delete('/api/test/allowlist/{contact_id}')
async def delete_test_allowlist(contact_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    contacts = await _approved_test_contacts(db)
    remaining = [c for c in contacts if c.get("id") != contact_id]
    if len(remaining) == len(contacts):
        raise HTTPException(404, "Test contact not found")
    saved = await set_module1_allowlist(db, remaining)
    return {"ok": True, "contacts": saved}


@app.post('/test/send')
async def test_send(payload: TestSendIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    contacts = await _approved_test_contacts(db)
    by_id = {c.get("id"): c for c in contacts}
    by_phone = {c.get("phone"): c for c in contacts if c.get("phone")}
    selected_ids = [str(x) for x in (payload.recipient_ids or payload.contact_ids or []) if str(x).strip()]
    targets = []
    if selected_ids:
        seen = set()
        for cid in selected_ids:
            c = by_id.get(cid)
            if not c or cid in seen:
                continue
            seen.add(cid)
            targets.append(c)
        if not targets:
            raise HTTPException(400, "Select at least one allowlisted test contact.")
    else:
        phone = normalize_phone(payload.phone)
        c = by_phone.get(phone)
        if not c:
            raise HTTPException(400, "Test endpoint is restricted to approved test contacts only.")
        targets = [c]

    channel = (payload.channel or "").upper()
    if channel not in {"WHATSAPP", "EMAIL"}:
        raise HTTPException(400, f"Unsupported channel '{channel}' (supported: WHATSAPP, EMAIL)")
    dry_run = payload.dry_run or payload.confirm is not True
    now_ist = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    qs = settings.quiet_hours_start or "09:30"
    qe = settings.quiet_hours_end or "19:30"
    live_quiet_hours = (not dry_run) and is_quiet_hours(now_ist.hour, now_ist.minute, qs, qe)
    from .services.html_sanitize import sanitize_html
    tpl = None
    if payload.template_id:
        tpl = (await db.execute(select(Template).where(
            Template.id == payload.template_id, Template.deleted_at.is_(None)))).scalar_one_or_none()
        if not tpl:
            raise HTTPException(404, "Template not found")
    footer = (settings.opt_out_footer or "").strip()
    subject_t = (tpl.subject if tpl and tpl.subject else None) or payload.subject or "Labha Sutra Test"
    inline_images = (tpl.inline_images_json or []) if tpl else []
    fallbacks = (tpl.fallback_map or {}) if tpl else {"Name": "there"}
    body_t = (tpl.body_template if tpl else payload.message) or payload.message
    raw_html = (tpl.html_body if tpl and tpl.html_body else payload.html_body)

    results = []
    for contact in targets:
        phone = contact.get("phone") or ""
        allowed_name = contact.get("name") or payload.name or "Test Lead"
        to_email = normalize_email(payload.email) if (payload.email and not selected_ids) else normalize_email(contact.get("email") or payload.email)
        if channel == "EMAIL" and not to_email:
            results.append({"name": allowed_name, "to": phone, "to_email": to_email, "channel": channel, "status": "skipped", "sent": False, "event_type": "SKIPPED", "error_reason": "Missing email for EMAIL test send."})
            continue
        if channel == "WHATSAPP" and not phone:
            results.append({"name": allowed_name, "to": phone, "to_email": to_email, "channel": channel, "status": "skipped", "sent": False, "event_type": "SKIPPED", "error_reason": "Missing phone for WHATSAPP test send."})
            continue
        if live_quiet_hours:
            results.append({"name": allowed_name, "to": phone, "to_email": to_email, "channel": channel, "status": "blocked_quiet_hours", "sent": False, "event_type": "BLOCKED_QUIET_HOURS", "error_reason": f"BLOCKED_QUIET_HOURS: live sends are blocked during quiet hours (IST {qs}-{qe}). Use Dry Run or send during allowed hours."})
            continue
        row = {"Name": allowed_name, "Phone": phone, "Email": to_email or ""}
        body = render_template(body_t, row, fallbacks)
        if tpl and getattr(tpl, "opt_out_footer", True) and footer and footer.lower() not in body.lower():
            body = body.rstrip() + "\n\n" + footer
        html_body = None
        if channel == "EMAIL" and raw_html:
            html_body = sanitize_html(render_template_html(raw_html, row, fallbacks))
            if tpl and getattr(tpl, "include_signature", True):
                from .services.erster_mond_signature import erster_mond_signature_html
                sig = sanitize_html(erster_mond_signature_html(include_signature=True))
                if sig and sig not in html_body:
                    html_body = html_body.rstrip() + "\n" + sig
            if tpl and getattr(tpl, "opt_out_footer", True) and footer and footer.lower() not in html_body.lower():
                from html import escape as _html_escape
                html_body = html_body.rstrip() + "<br><br><em>" + _html_escape(footer) + "</em>"
        subject = render_template(subject_t, row, fallbacks) if subject_t else "Labha Sutra Test"
        idem = hashlib.sha256(f"test|{phone or to_email}|{channel}|{body}".encode()).hexdigest()[:32]
        result = {"to": phone, "to_email": to_email, "name": allowed_name, "channel": channel, "body": body,
                  "subject": subject, "html_body": html_body,
                  "dry_run_effective": dry_run, "delay_applied_sec": 0,
                  "idempotency_key": idem, "timestamp": datetime.now(timezone.utc).isoformat()}
        if dry_run:
            result.update({"status": "dry_run", "sent": False, "event_type": "DRY_RUN",
                           "error_reason": "DRY_RUN: Simulation only ? no network send",
                           "detail": "Dry-run only. No message sent."})
            results.append(result)
            continue
        send_res = await CHANNEL_SENDERS[channel](
            {"to_email": to_email, "subject": subject, "body": body, "html_body": html_body,
             "inline_images": inline_images} if channel == "EMAIL"
            else {"to_phone": phone, "body": body}
        )
        event_type = send_res.get('event_type') or ("SENT" if send_res.get('ok') else "FAILED")
        error_reason = send_res.get('error_reason') or (
            None if event_type == "SENT" else "FAILED: " + str(send_res.get('error') or "Gateway rejected send")
        )
        result.update({"status": event_type.lower(), "sent": bool(send_res.get('ok')),
                       "event_type": event_type, "error_reason": error_reason,
                       "provider_response": send_res})
        try:
            tenant = (await db.execute(select(Tenant).order_by(Tenant.created_at.asc()).limit(1))).scalar_one_or_none()
            if tenant:
                camp = (await db.execute(select(Campaign).where(Campaign.tenant_id==tenant.id, Campaign.name=='Erster Mond ? Practice Test').limit(1))).scalar_one_or_none()
                if not camp:
                    camp = Campaign(tenant_id=tenant.id, name='Erster Mond ? Practice Test', channel='WHATSAPP', status='ACTIVE', owner_category='ERSTER_MOND', created_for='Erster Mond', bundle_type='AUTOMATION_ONLY', monthly_charge_inr=0.0, config_json={'internal_test':True})
                    db.add(camp); await db.flush()
                lead = (await db.execute(select(Lead).where(Lead.campaign_id==camp.id, Lead.normalized_phone==phone).limit(1))).scalar_one_or_none() if phone else None
                if not lead and phone:
                    lead = Lead(campaign_id=camp.id, raw_phone=phone, normalized_phone=phone, raw_columns_json={'Name': allowed_name, 'Phone': phone, 'Email': to_email or ''}, status_color='NONE')
                    db.add(lead); await db.flush()
                if lead:
                    ev_key = f"{idem}-{int(datetime.now(timezone.utc).timestamp() * 1000)}"
                    db.add(Event(lead_id=lead.id, event_type=event_type, channel=channel, idempotency_key=ev_key,
                                 payload_json={'event_type': event_type, 'error_reason': error_reason,
                                               'request': {'to': phone or to_email, 'body': body, 'channel': channel},
                                               'response': result, 'delivered': False}))
                db.add(SendLog(template_name="Manual test send", channel=channel, dry_run=False,
                               status=event_type, delay_applied_sec=0, error_reason=error_reason))
                await db.commit()
        except Exception:
            await db.rollback()
        results.append(result)

    if len(results) == 1:
        return results[0]
    return {
        "ok": True,
        "count": len(results),
        "dry_run_effective": dry_run,
        "channel": channel,
        "results": results,
        "status": "mixed" if len({r.get('status') for r in results}) > 1 else (results[0].get("status") if results else "empty"),
    }


# --- Quick Single Send
# --- Quick Single Send (one lead, one message, same dispatcher guardrails) ---
def _quick_phone(raw_phone: str, country_code: str) -> tuple[str, str | None, str | None]:
    raw = (raw_phone or "").strip()
    cc = (country_code or "+91").strip() or "+91"
    if not raw:
        return "", None, "INVALID_PHONE: missing mobile number"
    if raw.startswith("+"):
        return raw, normalize_phone(raw), phone_validation_reason(raw)
    digits = re.sub(r"\D", "", raw)
    valid, reason = validate_country_phone(cc, digits)
    combined = ("+" + cc.lstrip("+") + digits) if valid else raw
    if not valid:
        return combined, None, reason
    return combined, normalize_phone(combined), phone_validation_reason(combined)


def _quick_one_off_template(payload: QuickSendIn, channel: str, niche: str) -> Template:
    from .services.html_sanitize import sanitize_html
    label = (payload.name or "").strip() or (payload.email or "").strip() or (payload.phone or "").strip() or "message"
    return Template(
        name=f"Quick Send - {label}"[:200],
        channel=channel, channels_json=[channel], niche=niche,
        subject=payload.subject, body_template=payload.body or "",
        html_body=(sanitize_html(payload.html_body) if channel == "EMAIL" and payload.html_body else None),
        preheader=payload.preheader, include_signature=bool(payload.include_signature),
        opt_out_footer=True, is_active=False, fallback_map={},
    )


async def _quick_send_demo(db: AsyncSession, niche: str, requested_url: str | None) -> Dict[str, str]:
    registry = demo_registry_svc.load_registry()
    sim = {s.niche: s.last_index for s in (await db.execute(select(DemoState))).scalars().all()}
    demo, _used = demo_registry_svc.peek_demo(registry, niche, sim)
    dvars = demo_registry_svc.demo_variables(demo, None)
    url = (requested_url or "").strip() or dvars.get("DEMO_URL") or ""
    if url:
        dvars["DEMO_URL"] = url
        dvars["Demo_URL"] = url
    return dvars


def _quick_render(tpl: Template, channel: str, name: str, phone: str, email: str | None,
                  niche: str, dvars: Dict[str, str]) -> tuple[str | None, str, str | None, list[str]]:
    from html import escape as _html_escape
    from .services.html_sanitize import sanitize_html, find_unresolved_placeholders
    from .services.erster_mond_signature import erster_mond_signature_html
    row: Dict[str, Any] = {"Name": (name or "").strip() or "there", "Phone": phone,
                           "Email": email or "", "NICHE": niche, **dvars}
    fallbacks = tpl.fallback_map or {}
    body = render_template(tpl.body_template or "", row, fallbacks) if tpl.body_template else ""
    subject = render_template(tpl.subject or "", row, fallbacks) if tpl.subject else None
    footer = (settings.opt_out_footer or "").strip()
    if getattr(tpl, "opt_out_footer", True) and footer and footer.lower() not in body.lower():
        body = body.rstrip() + "\n\n" + footer
    html_body = None
    if channel == "EMAIL" and getattr(tpl, "html_body", None):
        html_body = sanitize_html(render_template_html(tpl.html_body, row, fallbacks))
        if getattr(tpl, "include_signature", True):
            sig = sanitize_html(erster_mond_signature_html(include_signature=True))
            if sig and sig not in html_body:
                html_body = html_body.rstrip() + "\n" + sig
        if getattr(tpl, "opt_out_footer", True) and footer and footer.lower() not in html_body.lower():
            html_body = html_body.rstrip() + "<br><br><em>" + _html_escape(footer) + "</em>"
    unresolved = find_unresolved_template(tpl.body_template, row, fallbacks)
    unresolved += find_unresolved_template(tpl.html_body, row, fallbacks)
    unresolved += find_unresolved_placeholders(body)
    if html_body:
        unresolved += find_unresolved_placeholders(html_body)
    return subject, body, html_body, sorted(set(unresolved))


@app.post('/api/outreach/quick-send/preview')
async def quick_send_preview(payload: QuickSendIn, db: AsyncSession = Depends(get_db)):
    channel = (payload.channel or "EMAIL").upper()
    if channel not in {"EMAIL", "WHATSAPP"}:
        raise HTTPException(400, f"Unsupported channel '{channel}' (supported: EMAIL, WHATSAPP)")
    tpl = None
    camp = None
    if payload.template_id:
        tpl = await db.get(Template, payload.template_id)
        if not tpl or tpl.deleted_at is not None:
            raise HTTPException(404, "Template not found")
        channel = (tpl.channel or channel).upper()
        camp = await db.get(Campaign, tpl.campaign_id)
    elif payload.campaign_id:
        camp = await db.get(Campaign, payload.campaign_id)
        if not camp:
            raise HTTPException(404, "Campaign not found")
    if tpl is None and not payload.body and not payload.html_body:
        raise HTTPException(400, "Provide template_id or body/html_body")
    niche = normalize_niche(payload.niche or (getattr(tpl, "niche", None) or "general"))
    if tpl is None:
        tpl = _quick_one_off_template(payload, channel, niche)
    tenant = None
    if camp:
        tenant = await db.get(Tenant, camp.tenant_id)
    if tenant is None:
        tenant = (await db.execute(select(Tenant).order_by(Tenant.created_at.asc()).limit(1))).scalar_one_or_none()
    cc = (payload.country_code or (getattr(camp, 'default_country_code', None) if camp else None) or "+91")
    combined, norm_phone, phone_err = _quick_phone(payload.phone, cc)
    email = normalize_email(payload.email) if payload.email else None
    dvars = await _quick_send_demo(db, niche, payload.demo_url)
    subject, body, html_body, unresolved = _quick_render(
        tpl, channel, payload.name, combined, email, niche, dvars)
    suppressed = await is_suppressed(db, norm_phone, email)
    now_ist = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    qs = getattr(tenant, "quiet_hours_start", None) or "21:30"
    qe = getattr(tenant, "quiet_hours_end", None) or "09:30"
    quiet = is_quiet_hours(now_ist.hour, now_ist.minute, qs, qe)
    blocks: List[str] = []
    if channel == "WHATSAPP" and not norm_phone:
        blocks.append(phone_err or "INVALID_PHONE")
    if channel == "EMAIL" and not email:
        blocks.append("Valid email is required for EMAIL")
    if suppressed:
        blocks.append("SUPPRESSED: recipient is on the opt-out list")
    if quiet:
        blocks.append("QUIET_HOURS: live send blocked during quiet hours (dry-run works; force=true overrides)")
    if unresolved:
        blocks.append("Unresolved placeholder(s): " + ", ".join(unresolved))
    return {
        "ok": True, "channel": channel, "template_id": payload.template_id, "niche": niche,
        "subject": subject, "body": body, "html": html_body,
        "demo_url": dvars.get("DEMO_URL") or "", "demo_name": dvars.get("DEMO_NAME") or None,
        "valid_phone": bool(norm_phone), "normalized_phone": norm_phone, "phone_error": phone_err,
        "valid_email": bool(email), "normalized_email": email, "suppressed": suppressed,
        "quiet_hours": quiet, "local_time_ist": now_ist.strftime("%H:%M"),
        "unresolved": unresolved, "live_blocked": bool(blocks), "blocking_reasons": blocks,
    }


@app.post('/api/outreach/quick-send')
async def quick_send(payload: QuickSendIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    requested_channel = (payload.channel or "EMAIL").upper()
    if requested_channel not in {"EMAIL", "WHATSAPP"}:
        raise HTTPException(400, f"Unsupported channel '{requested_channel}' (supported: EMAIL, WHATSAPP)")
    tpl = None
    if payload.template_id:
        tpl = await db.get(Template, payload.template_id)
        if not tpl or tpl.deleted_at is not None:
            raise HTTPException(404, "Template not found")
    channel = ((tpl.channel if tpl else None) or requested_channel).upper()
    camp = None
    if payload.campaign_id:
        camp = await db.get(Campaign, payload.campaign_id)
        if not camp:
            raise HTTPException(404, "Campaign not found")
        if tpl and tpl.campaign_id != camp.id:
            raise HTTPException(400, "Template does not belong to the selected campaign")
    elif tpl:
        camp = await db.get(Campaign, tpl.campaign_id)
        if not camp:
            raise HTTPException(404, "Campaign not found for template")
    if camp:
        tenant = await db.get(Tenant, camp.tenant_id)
        if not tenant:
            raise HTTPException(404, "Tenant not found")
    else:
        tenant = (await db.execute(select(Tenant).order_by(Tenant.created_at.asc()).limit(1))).scalar_one_or_none()
        if not tenant:
            raise HTTPException(400, "Create a tenant first")
        camp = (await db.execute(select(Campaign).where(
            Campaign.tenant_id == tenant.id, Campaign.name == "Quick Single Send").limit(1))).scalar_one_or_none()
        if not camp:
            camp = Campaign(tenant_id=tenant.id, name="Quick Single Send", channel=channel,
                            status="ACTIVE", config_json={"quick_send": True})
            db.add(camp)
            await db.flush()
    if not payload.body and not payload.html_body and not tpl:
        raise HTTPException(400, "Provide template_id or body/html_body")
    cc = (payload.country_code or getattr(camp, 'default_country_code', None) or "+91")
    combined, norm_phone, phone_err = _quick_phone(payload.phone, cc)
    email = normalize_email(payload.email) if payload.email else None
    if channel == "EMAIL" and not email:
        raise HTTPException(400, "Valid email is required for EMAIL quick send.")
    if channel == "WHATSAPP" and not norm_phone:
        raise HTTPException(400, phone_err or "Valid mobile number is required for WHATSAPP quick send.")
    niche = normalize_niche(payload.niche or (getattr(tpl, "niche", None) or "general"))
    one_off = tpl is None
    if one_off:
        tpl = _quick_one_off_template(payload, channel, niche)
        tpl.campaign_id = camp.id
        db.add(tpl)
        await db.flush()
    row: Dict[str, Any] = {"Name": (payload.name or "").strip() or "Lead",
                           "Phone": combined, "Email": email or "", "Niche": niche}
    if payload.demo_url and payload.demo_url.strip():
        row["Demo_URL"] = payload.demo_url.strip()
    dry_run = payload.dry_run
    if payload.dry_run is False and payload.confirm is not True:
        dry_run = True
    try:
        summary = await _import_rows(db, camp, [row], "quick_send",
                                     country_code=cc, upsert=True)
        lead_uid = (summary.get("lead_uids") or [None])[0]
        if not lead_uid:
            raise HTTPException(500, "Quick send lead could not be created")
        lead = (await db.execute(select(Lead).where(
            Lead.campaign_id == camp.id, Lead.lead_uid == lead_uid).limit(1))).scalar_one()
        lead.niche = niche
        if payload.demo_url and payload.demo_url.strip():
            lead.demo_url = payload.demo_url.strip()
        await db.flush()
        dispatch = await dispatch_campaign(
            db, camp, tenant, tpl, [lead], dry_run=dry_run, force=payload.force,
            check_whatsapp=payload.check_whatsapp, commit_each_send=True)
    finally:
        if one_off:
            tpl.deleted_at = datetime.now(timezone.utc)
            await db.commit()
    return {
        "ok": True, "dry_run_effective": dry_run, "channel": channel,
        "campaign_id": camp.id, "template_id": tpl.id, "one_off_template": one_off,
        "lead_uid": lead_uid, "lead_updated": bool(summary.get("updated")),
        "demo_url": lead.demo_url, "dispatch": dispatch,
    }


# --- Module 3: Follow-Up, Updates & Appointment Booking ---
class TrackerIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: Optional[str] = None
    email: Optional[str] = None
    campaign_id: Optional[str] = None
    owner: str = "Unassigned"
    status: str = "PENDING"
    notes: str = ""
    form_url: Optional[str] = None
    proof_url: Optional[str] = None
    appointment_at: Optional[datetime] = None
    reminder_at: Optional[datetime] = None
    reminder_channel: str = "WHATSAPP"


class TrackerStatusIn(BaseModel):
    status: str
    notes: str = ""
    proof_url: Optional[str] = None
    actor: str = "operator"


class TrackerReminderIn(BaseModel):
    tracker_ids: List[str] = Field(default_factory=list)
    dry_run: bool = True
    confirm: bool = False


class FormSubmitIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: Optional[str] = None
    email: Optional[str] = None
    form_url: Optional[str] = None
    proof_url: Optional[str] = None
    notes: str = ""


_TRACKER_JOBS: Dict[str, Any] = {}


def _serialize_tracker(t: Tracker) -> Dict[str, Any]:
    return {"id": t.id, "name": t.name, "phone": t.phone, "normalized_phone": t.normalized_phone,
            "email": t.email, "campaign_id": t.campaign_id, "owner": t.owner, "status": t.status,
            "notes": t.notes, "form_url": t.form_url, "proof_url": t.proof_url,
            "appointment_at": t.appointment_at.isoformat() if t.appointment_at else None,
            "reminder_at": t.reminder_at.isoformat() if t.reminder_at else None,
            "reminder_channel": t.reminder_channel, "stopped": bool(t.stopped),
            "ics_uid": t.ics_uid, "created_at": t.created_at.isoformat() if t.created_at else None,
            "updated_at": t.updated_at.isoformat() if t.updated_at else None}


@app.get('/trackers')
async def list_trackers(status: Optional[str] = None, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    q = select(Tracker).order_by(Tracker.created_at.desc())
    if status:
        q = q.where(Tracker.status == status.upper())
    rows = (await db.execute(q.limit(500))).scalars().all()
    return {"ok": True, "trackers": [_serialize_tracker(t) for t in rows], "statuses": list(TRACKER_STATUSES)}


@app.post('/trackers')
async def create_tracker(payload: TrackerIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    if payload.status not in TRACKER_STATUSES:
        raise HTTPException(400, f"status must be one of: {', '.join(TRACKER_STATUSES)}")
    phone = normalize_phone(payload.phone) if payload.phone else None
    if payload.phone and not phone:
        raise HTTPException(400, phone_validation_reason(payload.phone) or "Invalid phone")
    email = normalize_email(payload.email or "") or None
    if payload.email and not email:
        raise HTTPException(400, "Invalid email address.")
    t = Tracker(name=payload.name.strip(), phone=payload.phone, normalized_phone=phone, email=email,
                campaign_id=payload.campaign_id, owner=payload.owner, status=payload.status,
                notes=payload.notes, form_url=payload.form_url, proof_url=payload.proof_url,
                appointment_at=payload.appointment_at, reminder_at=payload.reminder_at,
                reminder_channel=payload.reminder_channel.upper())
    db.add(t)
    await db.flush()
    db.add(TrackerEntry(tracker_id=t.id, status=t.status, notes=payload.notes,
                        proof_url=payload.proof_url, actor=payload.owner))
    await db.commit()
    await db.refresh(t)
    return {"ok": True, "tracker": _serialize_tracker(t)}


@app.get('/trackers/{tracker_id}')
async def get_tracker(tracker_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    t = await db.get(Tracker, tracker_id)
    if not t:
        raise HTTPException(404, "Tracker not found")
    entries = (await db.execute(select(TrackerEntry).where(TrackerEntry.tracker_id == t.id).order_by(TrackerEntry.created_at.asc()))).scalars().all()
    return {"ok": True, "tracker": _serialize_tracker(t),
            "entries": [{"id": e.id, "status": e.status, "notes": e.notes, "proof_url": e.proof_url,
                         "actor": e.actor, "created_at": e.created_at.isoformat() if e.created_at else None} for e in entries]}


@app.post('/trackers/{tracker_id}/status')
async def update_tracker_status(tracker_id: str, payload: TrackerStatusIn,
                                db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    t = await db.get(Tracker, tracker_id)
    if not t:
        raise HTTPException(404, "Tracker not found")
    target = payload.status.upper()
    if target not in TRACKER_STATUSES:
        raise HTTPException(400, f"status must be one of: {', '.join(TRACKER_STATUSES)}")
    if target == "OPTED_OUT":
        t.stopped = True
    elif target != t.status:
        if not can_transition(t.status, target):
            raise HTTPException(400, f"Invalid transition {t.status} -> {target}")
    t.status = target
    if payload.notes:
        t.notes = payload.notes
    if payload.proof_url is not None:
        t.proof_url = payload.proof_url
    db.add(TrackerEntry(tracker_id=t.id, status=target, notes=payload.notes,
                        proof_url=payload.proof_url, actor=payload.actor))
    await db.commit()
    await db.refresh(t)
    return {"ok": True, "tracker": _serialize_tracker(t)}


@app.get('/trackers/{tracker_id}/calendar.ics')
async def tracker_ics(tracker_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    t = await db.get(Tracker, tracker_id)
    if not t:
        raise HTTPException(404, "Tracker not found")
    return Response(content=build_ics(t), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="labha-followup-{t.id[:8]}.ics"'})


@app.post('/trackers/{tracker_id}/stop')
async def stop_tracker(tracker_id: str, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    t = await db.get(Tracker, tracker_id)
    if not t:
        raise HTTPException(404, "Tracker not found")
    t.stopped = True
    await db.commit()
    return {"ok": True, "stopped": True}


async def _run_tracker_job(job_id: str, tracker_ids: List[str], dry_run: bool, confirm: bool):
    job = _TRACKER_JOBS[job_id]
    try:
        async with SessionLocal() as db:
            result = await send_tracker_reminders(db, tracker_ids, dry_run=dry_run, confirm=confirm, progress=job)
            job.update({"status": "done", "result": result, "waiting": False, "next_delay_sec": None, "next_send_at": None})
    except Exception as e:
        job.update({"status": "failed", "error": f"{type(e).__name__}: {e}", "waiting": False,
                    "next_delay_sec": None, "next_send_at": None})


@app.post('/trackers/reminders')
async def send_tracker_job(payload: TrackerReminderIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    if not payload.tracker_ids:
        raise HTTPException(400, "tracker_ids is required")
    dry_run = payload.dry_run or payload.confirm is not True
    if dry_run:
        result = await send_tracker_reminders(db, payload.tracker_ids, dry_run=True)
        return {"ok": True, "job_id": None, "background": False, **result}
    job_id = uuid.uuid4().hex
    _TRACKER_JOBS[job_id] = {"job_id": job_id, "status": "running", "waiting": False,
                             "sent_live": 0, "total": len(payload.tracker_ids), "result": None}
    asyncio.create_task(_run_tracker_job(job_id, payload.tracker_ids, False, True))
    return {"ok": True, "job_id": job_id, "background": True, "status": "running"}


@app.get('/trackers/jobs/{job_id}')
async def get_tracker_job(job_id: str, _=Depends(require_api_key)):
    job = _TRACKER_JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Tracker job not found")
    return job


@app.get('/trackers/export.csv')
async def export_trackers_csv(db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    rows = (await db.execute(select(Tracker).order_by(Tracker.created_at.desc()))).scalars().all()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Name", "Phone", "Email", "Owner", "Status", "Notes", "Form URL", "Appointment"])
    for t in rows:
        w.writerow([sanitize_export_cell(v) for v in [
            t.name, t.normalized_phone or t.phone or "", t.email or "", t.owner, t.status,
            t.notes, t.form_url or "", t.appointment_at.isoformat() if t.appointment_at else ""]])
    return Response(content="\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="labha-trackers.csv"'})


@app.post('/webhooks/form-submit')
async def webhook_form_submit(request: Request, db: AsyncSession = Depends(get_db)):
    raw = await request.body()
    if not verify_webhook_hmac(raw, settings.tracker_reminder_secret, request.headers.get('x-webhook-signature')):
        raise HTTPException(401, "Invalid webhook signature")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        raise HTTPException(400, "Invalid JSON")
    payload = FormSubmitIn(**data)
    phone = normalize_phone(payload.phone) if payload.phone else None
    email = normalize_email(payload.email or "") or None
    existing = None
    if phone:
        existing = (await db.execute(select(Tracker).where(Tracker.normalized_phone == phone).limit(1))).scalar_one_or_none()
    if existing is None and email:
        existing = (await db.execute(select(Tracker).where(Tracker.email == email).limit(1))).scalar_one_or_none()
    if existing is None:
        existing = Tracker(name=payload.name, phone=payload.phone, normalized_phone=phone, email=email,
                           form_url=payload.form_url, notes=payload.notes)
        db.add(existing)
        await db.flush()
    existing.status = "CLAIMED_SUBMITTED"
    existing.proof_url = payload.proof_url or existing.proof_url
    if payload.notes:
        existing.notes = payload.notes
    db.add(TrackerEntry(tracker_id=existing.id, status="CLAIMED_SUBMITTED", notes=payload.notes,
                        proof_url=payload.proof_url, actor="form-webhook"))
    await db.commit()
    return {"ok": True, "tracker": _serialize_tracker(existing)}
