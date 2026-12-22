from __future__ import annotations
import io, csv, json, os, hmac, hashlib, time
from contextlib import asynccontextmanager
from typing import List, Dict, Any, Optional
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse, FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from .config import settings
from .database import init_db, get_db, SessionLocal
from .models import Tenant, Campaign, Template, Lead, Event, Suppression
from .services.parser import render_template, normalize_phone, normalize_email
from .services.dedup import dedupe_rows
from .services.dispatcher import dispatch_campaign, record_reply
from .services.leakage import compute_leakage, leakage_markdown
from .services.ownership import merge_ownership, generate_apps_script, can_bot_write
from datetime import datetime, timezone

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
    yield

app = FastAPI(title=settings.app_name, version="0.2.0", description="Lead leakage & revenue recovery automation engine by Erster Mond", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list or ["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web"))
if os.path.isdir(WEB_DIR):
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

# --- simple in-memory rate limit for admin unlock (per process) ---
_unlock_attempts: dict[str, list[float]] = {}
_UNLOCK_WINDOW_SEC = 60
_UNLOCK_MAX_ATTEMPTS = 5
_ADMIN_SESSION_COOKIE = "labha_admin_session"
_ADMIN_SESSION_TTL = 60 * 60 * 8  # 8 hours

def _client_ip(request: Request) -> str:
    forwarded = request.headers.get('x-forwarded-for')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.client.host if request.client else 'unknown'

def _sign_session(payload: str) -> str:
    secret = (settings.session_secret or settings.secret_key or 'dev-secret').encode('utf-8')
    sig = hmac.new(secret, payload.encode('utf-8'), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"

def _verify_session(token: str | None) -> bool:
    if not token or '.' not in token:
        return False
    payload, sig = token.rsplit('.', 1)
    expected = _sign_session(payload).rsplit('.', 1)[1]
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        ts = int(payload.split(':')[0])
    except Exception:
        return False
    return (time.time() - ts) <= _ADMIN_SESSION_TTL

def require_api_key(x_api_key: str | None = Header(default=None)):
    if settings.admin_api_key and x_api_key != settings.admin_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")
    return True

def require_admin_session(request: Request):
    token = request.cookies.get(_ADMIN_SESSION_COOKIE)
    if not _verify_session(token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return True

class TenantIn(BaseModel):
    name: str
    plan_mode: str = "INTERNAL_FREE"
    daily_limit: int = 500
    deal_value_default: float = 10000.0
    quiet_hours_start: str = "09:30"
    quiet_hours_end: str = "19:30"
    timezone: str = "Asia/Kolkata"
    preferences_json: Dict[str, Any] = Field(default_factory=dict)
class TenantPrefsIn(BaseModel):
    preferences_json: Dict[str, Any] = Field(default_factory=dict)
class CampaignIn(BaseModel):
    tenant_id: str
    name: str
    channel: str = "WHATSAPP"
    sheet_id: Optional[str] = None
    sheet_url: Optional[str] = None
    daily_limit: int = 200
    max_per_contact: int = 3
    owner_category: str = "CLIENT"  # ERSTER_MOND|PERSONAL|CLIENT
    created_for: Optional[str] = None
    bundle_type: str = "AUTOMATION_ONLY"  # AUTOMATION_ONLY|COMBINED_PLAN
    monthly_charge_inr: float = 0.0
    status: str = "DRAFT"
    expires_at: Optional[datetime] = None
    column_ownership_json: Dict[str, str] = Field(default_factory=dict)
    config_json: Dict[str, Any] = Field(default_factory=dict)

class CampaignPatchIn(BaseModel):
    name: Optional[str] = None
    channel: Optional[str] = None
    sheet_id: Optional[str] = None
    sheet_url: Optional[str] = None
    status: Optional[str] = None
    owner_category: Optional[str] = None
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
    channel: str = "WHATSAPP"  # WHATSAPP|EMAIL|SMS|WHATSAPP_CHANNEL
    subject: Optional[str] = None
    body_template: str
    fallback_map: Dict[str, str] = Field(default_factory=dict)
    media_url: Optional[str] = None
    cta_links: List[Dict[str, str]] = Field(default_factory=list)
class PreviewIn(BaseModel):
    template_body: str
    subject: Optional[str] = None
    fallback_map: Dict[str, str] = Field(default_factory=dict)
    rows: List[Dict[str, Any]]
class SendIn(BaseModel):
    template_id: str
    dry_run: bool = True
    confirm: bool = False
    force: bool = False
    limit: int = 100
class ReplyIn(BaseModel):
    lead_uid: str
    message: str
    channel: str = "WHATSAPP"
class LockIn(BaseModel):
    human_lock: bool
    status_color: Optional[str] = None
    note: Optional[str] = None
class SuppressionIn(BaseModel):
    phone: Optional[str] = None
    email: Optional[str] = None
    reason: str = "opt_out"
class TestSendIn(BaseModel):
    phone: str
    name: str = "Test Lead"
    channel: str = "WHATSAPP"
    message: str = "Hi [Name], this is a Labha Sutra test from Erster Mond. Reply YES if received."
    dry_run: bool = True
    confirm: bool = False

class AdminUnlockIn(BaseModel):
    code: str = Field(min_length=1)

class PricingEstimateIn(BaseModel):
    channels: List[str] = Field(default_factory=lambda: ["WHATSAPP"])
    daily_messages: int = 100
    duration_days: int = 30
    contacts: int = 500
    managed: bool = False

@app.get('/health')
async def health():
    return {"ok": True, "service": settings.app_name, "env": settings.env, "version": "0.2.0"}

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

# --- Admin access (discreet; no PIN hints) ---
@app.post('/api/admin/unlock')
async def admin_unlock(payload: AdminUnlockIn, request: Request):
    ip = _client_ip(request)
    now = time.time()
    attempts = [t for t in _unlock_attempts.get(ip, []) if now - t < _UNLOCK_WINDOW_SEC]
    if len(attempts) >= _UNLOCK_MAX_ATTEMPTS:
        _unlock_attempts[ip] = attempts
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    configured = (settings.admin_pin or '').strip()
    # Always perform comparison shape; never reveal whether PIN is configured in a specific way beyond generic failure.
    ok = bool(configured) and hmac.compare_digest(payload.code, configured)
    if not ok:
        attempts.append(now)
        _unlock_attempts[ip] = attempts
        raise HTTPException(status_code=401, detail="Invalid access code.")
    _unlock_attempts[ip] = []
    token = _sign_session(f"{int(now)}:admin")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        _ADMIN_SESSION_COOKIE,
        token,
        max_age=_ADMIN_SESSION_TTL,
        httponly=True,
        secure=(settings.env.lower() == 'prod'),
        samesite='lax',
        path='/',
    )
    return resp

@app.post('/api/admin/logout')
async def admin_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(_ADMIN_SESSION_COOKIE, path='/')
    return resp

@app.get('/api/admin/session')
async def admin_session(request: Request):
    return {"ok": True, "authenticated": _verify_session(request.cookies.get(_ADMIN_SESSION_COOKIE))}

@app.get('/api/admin/hub')
async def admin_hub(request: Request, db: AsyncSession = Depends(get_db), _=Depends(require_admin_session)):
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
    channels = [str(c).upper() for c in (payload.channels or ['WHATSAPP']) if str(c).upper() in {'WHATSAPP','EMAIL','SMS'}]
    if not channels:
        channels = ['WHATSAPP']
    daily = max(1, min(int(payload.daily_messages or 1), 50000))
    days = max(1, min(int(payload.duration_days or 30), 3650))
    contacts = max(1, min(int(payload.contacts or 1), 1000000))
    # Simple transparent INR estimate (platform/ops; provider pass-through may apply)
    per_channel_base = {'WHATSAPP': 499, 'EMAIL': 199, 'SMS': 299}
    per_msg = {'WHATSAPP': 0.35, 'EMAIL': 0.02, 'SMS': 0.18}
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
            "Estimate for Erster Mond automation platform/setup. Actual WhatsApp/SMS provider charges may apply.",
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

# Campaigns
@app.post('/campaigns')
async def create_campaign(payload: CampaignIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    tenant = await db.get(Tenant, payload.tenant_id)
    if not tenant: raise HTTPException(404, 'Tenant not found')
    data = payload.model_dump()
    if not data.get('column_ownership_json'):
        data['column_ownership_json'] = merge_ownership({}, [])
    c = Campaign(**data); db.add(c); await db.commit(); await db.refresh(c); return c

@app.get('/campaigns')
async def list_campaigns(tenant_id: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Campaign).order_by(Campaign.created_at.desc())
    if tenant_id: q = q.where(Campaign.tenant_id == tenant_id)
    return (await db.execute(q)).scalars().all()

@app.get('/campaigns/{campaign_id}')
async def get_campaign(campaign_id: str, db: AsyncSession = Depends(get_db)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    return c

@app.patch('/campaigns/{campaign_id}')
async def patch_campaign(campaign_id: str, payload: CampaignPatchIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    data = payload.model_dump(exclude_unset=True)
    if 'column_ownership_json' in data and data['column_ownership_json'] is not None:
        data['column_ownership_json'] = merge_ownership(data['column_ownership_json'], list((data['column_ownership_json'] or {}).keys()))
    for k,v in data.items():
        setattr(c, k, v)
    await db.commit(); await db.refresh(c); return c

@app.patch('/campaigns/{campaign_id}/status')
async def update_campaign_status(campaign_id: str, status: str = Query(..., pattern="^(DRAFT|ACTIVE|PAUSED|EXPIRED|ARCHIVED)$"), db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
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
async def get_apps_script(campaign_id: str, db: AsyncSession = Depends(get_db)):
    c = await db.get(Campaign, campaign_id)
    if not c: raise HTTPException(404, 'Campaign not found')
    ownership = merge_ownership(c.column_ownership_json or {}, [])
    script = generate_apps_script(sheet_id=c.sheet_id or 'YOUR_SHEET_ID', api_base='http://localhost:8000', api_key_placeholder='labha-admin-dev-key', ownership=ownership)
    return PlainTextResponse(script, media_type='text/plain')

# Templates
@app.post('/templates')
async def create_template(payload: TemplateIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, payload.campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    t = Template(**payload.model_dump()); db.add(t); await db.commit(); await db.refresh(t); return t

@app.get('/templates')
async def list_templates(campaign_id: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Template).order_by(Template.created_at.desc())
    if campaign_id: q = q.where(Template.campaign_id == campaign_id)
    return (await db.execute(q)).scalars().all()

@app.post('/templates/preview')
async def preview_template(payload: PreviewIn):
    previews = []
    for row in payload.rows[:3]:
        previews.append({
            "input": row,
            "subject": render_template(payload.subject or "", row, payload.fallback_map) if payload.subject else None,
            "body": render_template(payload.template_body, row, payload.fallback_map),
        })
    return {"count": len(previews), "previews": previews}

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

@app.post('/campaigns/{campaign_id}/leads/import')
async def import_leads(campaign_id: str, file: UploadFile = File(...), db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    content = await file.read(); name = (file.filename or '').lower()
    if name.endswith('.csv'): rows = _rows_from_csv(content)
    elif name.endswith(('.xlsx','.xlsm','.xls')): rows = _rows_from_xlsx(content)
    else:
        try: rows = _rows_from_csv(content)
        except Exception: raise HTTPException(400, 'Unsupported file type. Upload .csv or .xlsx')
    unique, duplicates = dedupe_rows(rows)
    # update ownership columns
    cols = []
    for row in unique:
        for k in row.keys():
            if not str(k).startswith('_') and k not in cols: cols.append(k)
    camp.column_ownership_json = merge_ownership(camp.column_ownership_json or {}, cols)
    created = 0
    for row in unique:
        lead = Lead(campaign_id=campaign_id, raw_phone=None, normalized_phone=row.get('_normalized_phone'), email=row.get('_normalized_email'),
                    raw_columns_json={k: v for k, v in row.items() if not k.startswith('_')})
        for k, v in row.items():
            if str(k).startswith('_'): continue
            lk = str(k).lower()
            if any(x in lk for x in ['phone','mobile','whatsapp','contact','number']) and v:
                lead.raw_phone = str(v); break
        db.add(lead); await db.flush()
        db.add(Event(lead_id=lead.id, event_type='IMPORTED', channel=camp.channel, payload_json={'source_file': file.filename}))
        created += 1
    await db.commit()
    return {"ok": True, "campaign_id": campaign_id, "filename": file.filename, "rows_total": len(rows), "imported": created, "duplicates_skipped": len(duplicates), "duplicate_examples": duplicates[:5], "columns": cols}

@app.get('/campaigns/{campaign_id}/leads')
async def list_leads(campaign_id: str, status_color: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Lead).where(Lead.campaign_id == campaign_id).order_by(Lead.created_at.desc())
    if status_color: q = q.where(Lead.status_color == status_color.upper())
    return (await db.execute(q)).scalars().all()

@app.patch('/leads/{lead_uid}/lock')
async def set_lead_lock(lead_uid: str, payload: LockIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead: raise HTTPException(404, 'Lead not found')
    lead.human_lock = payload.human_lock
    if payload.status_color: lead.status_color = payload.status_color.upper()
    lead.last_event_at = datetime.now(timezone.utc)
    db.add(Event(lead_id=lead.id, event_type='HUMAN_LOCK', payload_json={"human_lock": payload.human_lock, "status_color": lead.status_color, "note": payload.note}))
    await db.commit(); return {"ok": True, "lead_uid": lead.lead_uid, "human_lock": lead.human_lock, "status_color": lead.status_color}

# Send / reply / tracking
@app.post('/campaigns/{campaign_id}/send')
async def send_campaign(campaign_id: str, payload: SendIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp: raise HTTPException(404, 'Campaign not found')
    tenant = await db.get(Tenant, camp.tenant_id)
    template = await db.get(Template, payload.template_id)
    if not template or template.campaign_id != campaign_id: raise HTTPException(404, 'Template not found for this campaign')
    dry_run = payload.dry_run
    if payload.dry_run is False and payload.confirm is not True:
        dry_run = True
    leads = (await db.execute(select(Lead).where(Lead.campaign_id == campaign_id).order_by(Lead.created_at.asc()).limit(payload.limit))).scalars().all()
    result = await dispatch_campaign(db, camp, tenant, template, leads, dry_run=dry_run, force=payload.force)
    result.update({"dry_run_effective": dry_run, "campaign_id": campaign_id, "template_id": payload.template_id})
    return result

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

# Safe test endpoint (restricted to approved test numbers only)
def _approved_test_numbers() -> dict[str, str]:
    return {
        normalize_phone(settings.test_contact_1_phone): settings.test_contact_1_name,
        normalize_phone(settings.test_contact_2_phone): settings.test_contact_2_name,
    }

@app.get('/api/test/contacts')
async def test_contacts(_=Depends(require_api_key)):
    nums = _approved_test_numbers()
    return {"ok": True, "contacts": [{"name": v, "phone": k} for k, v in nums.items()]}

@app.post('/test/send')
async def test_send(payload: TestSendIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    phone = normalize_phone(payload.phone)
    allowed = _approved_test_numbers()
    if phone not in allowed:
        raise HTTPException(400, "Test endpoint is restricted to approved test contacts only.")
    allowed_name = allowed.get(phone) or payload.name
    dry_run = payload.dry_run
    if payload.dry_run is False and payload.confirm is not True:
        dry_run = True
    body = render_template(payload.message, {"Name": allowed_name, "Phone": phone}, {"Name": "there"})
    idem = hashlib.sha256(f"test|{phone}|{payload.channel}|{body}".encode()).hexdigest()[:32]
    result = {"to": phone, "name": allowed_name, "channel": payload.channel, "body": body, "dry_run_effective": dry_run, "idempotency_key": idem, "timestamp": datetime.now(timezone.utc).isoformat()}
    if dry_run:
        result.update({"status": "dry_run", "sent": False, "detail": "Dry-run only. No message sent."})
    else:
        # send via configured adapter
        if payload.channel.upper() == 'WHATSAPP':
            from .adapters.whatsapp import send_whatsapp
            send_res = await send_whatsapp({"to_phone": phone, "body": body})
        elif payload.channel.upper() == 'EMAIL':
            from .adapters.email_smtp import send_email
            send_res = await send_email({"to_email": payload.name, "subject": "Labha Sutra Test", "body": body})
        else:
            from .adapters.sms_stub import send_sms
            send_res = await send_sms({"to_phone": phone, "body": body})
        result.update({"status": "sent" if send_res.get('ok') else "failed", "sent": bool(send_res.get('ok')), "provider_response": send_res})
    # log to a dedicated internal test campaign for auditability
    try:
        tenant = (await db.execute(select(Tenant).order_by(Tenant.created_at.asc()))).scalar_one_or_none()
        if tenant:
            camp = (await db.execute(select(Campaign).where(Campaign.tenant_id==tenant.id, Campaign.name=='Erster Mond — Practice Test').limit(1))).scalar_one_or_none()
            if not camp:
                camp = Campaign(tenant_id=tenant.id, name='Erster Mond — Practice Test', channel='WHATSAPP', status='ACTIVE', owner_category='ERSTER_MOND', created_for='Erster Mond', bundle_type='AUTOMATION_ONLY', monthly_charge_inr=0.0, config_json={'internal_test':True})
                db.add(camp); await db.flush()
            lead = (await db.execute(select(Lead).where(Lead.campaign_id==camp.id, Lead.normalized_phone==phone).limit(1))).scalar_one_or_none()
            if not lead:
                lead = Lead(campaign_id=camp.id, raw_phone=phone, normalized_phone=phone, raw_columns_json={'Name': allowed_name, 'Phone': phone}, status_color='NONE')
                db.add(lead); await db.flush()
            db.add(Event(lead_id=lead.id, event_type=('DRY_RUN' if dry_run else ('SENT' if result.get('sent') else 'FAILED')), channel=payload.channel.upper(), idempotency_key=idem, payload_json={'request': {'to': phone, 'body': body, 'channel': payload.channel}, 'response': result}))
            await db.commit()
    except Exception:
        await db.rollback()
    return result
