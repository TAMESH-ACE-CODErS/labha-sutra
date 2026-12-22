from __future__ import annotations
import io
import csv
from contextlib import asynccontextmanager
from typing import List, Dict, Any, Optional
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession
from .config import settings
from .database import init_db, get_db, SessionLocal
from .models import Tenant, Campaign, Template, Lead, Event, Suppression
from .services.parser import render_template, normalize_phone, normalize_email
from .services.dedup import dedupe_rows
from .services.dispatcher import dispatch_campaign, record_reply
from .services.leakage import compute_leakage, leakage_markdown
from datetime import datetime, timezone
import os


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).limit(1))).scalar_one_or_none()
        if not t:
            db.add(Tenant(name="Erster Mond", plan_mode="INTERNAL_FREE", daily_limit=1000, deal_value_default=10000.0))
            await db.commit()
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", description="Lead leakage & revenue recovery automation engine by Erster Mond", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web"))
if os.path.isdir(WEB_DIR):
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


def require_api_key(x_api_key: str | None = Header(default=None)):
    # allow in dev if no key configured; enforce when set and not debug-open
    if settings.admin_api_key and x_api_key != settings.admin_api_key:
        # also allow public read endpoints; mutating endpoints call this
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")
    return True


# ---------- Schemas ----------
class TenantIn(BaseModel):
    name: str
    plan_mode: str = "INTERNAL_FREE"
    daily_limit: int = 500
    deal_value_default: float = 10000.0
    quiet_hours_start: str = "21:30"
    quiet_hours_end: str = "09:30"
    timezone: str = "Asia/Kolkata"

class CampaignIn(BaseModel):
    tenant_id: str
    name: str
    channel: str = "WHATSAPP"
    sheet_id: Optional[str] = None
    daily_limit: int = 200
    max_per_contact: int = 3

class TemplateIn(BaseModel):
    campaign_id: str
    name: str
    channel: str = "WHATSAPP"
    subject: Optional[str] = None
    body_template: str
    fallback_map: Dict[str, str] = Field(default_factory=dict)
    media_url: Optional[str] = None
    cta_links: List[Dict[str, str]] = Field(default_factory=list)

class LeadIn(BaseModel):
    campaign_id: str
    raw_columns: Dict[str, Any] = Field(default_factory=dict)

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
    status_color: Optional[str] = None  # NONE|RED|YELLOW|GREEN
    note: Optional[str] = None

class SuppressionIn(BaseModel):
    phone: Optional[str] = None
    email: Optional[str] = None
    reason: str = "opt_out"


# ---------- Health / root ----------
@app.get("/health")
async def health():
    return {"ok": True, "service": settings.app_name, "env": settings.env, "version": "0.1.0"}

@app.get("/api")
async def api_root():
    return {"ok": True, "message": "Labha Sutra API", "docs": "/docs", "health": "/health"}

@app.get("/")
async def index():
    index_path = os.path.join(WEB_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"ok": True, "message": "Labha Sutra API running. See /docs"}

@app.get("/dashboard")
async def dashboard():
    path = os.path.join(WEB_DIR, "dashboard.html")
    if os.path.exists(path):
        return FileResponse(path)
    raise HTTPException(404, "Dashboard not found")


# ---------- Tenants ----------
@app.post("/tenants")
async def create_tenant(payload: TenantIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    t = Tenant(**payload.model_dump())
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return t

@app.get("/tenants")
async def list_tenants(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Tenant).order_by(Tenant.created_at.desc()))).scalars().all()
    return rows


# ---------- Campaigns ----------
@app.post("/campaigns")
async def create_campaign(payload: CampaignIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    tenant = await db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found")
    c = Campaign(**payload.model_dump())
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return c

@app.get("/campaigns")
async def list_campaigns(tenant_id: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Campaign).order_by(Campaign.created_at.desc())
    if tenant_id:
        q = q.where(Campaign.tenant_id == tenant_id)
    return (await db.execute(q)).scalars().all()

@app.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: str, db: AsyncSession = Depends(get_db)):
    c = await db.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(404, "Campaign not found")
    return c

@app.patch("/campaigns/{campaign_id}/status")
async def update_campaign_status(campaign_id: str, status: str = Query(..., pattern="^(DRAFT|ACTIVE|PAUSED|EXPIRED|ARCHIVED)$"), db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    c = await db.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(404, "Campaign not found")
    c.status = status
    await db.commit()
    return {"ok": True, "campaign_id": c.id, "status": c.status}


# ---------- Templates ----------
@app.post("/templates")
async def create_template(payload: TemplateIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, payload.campaign_id)
    if not camp:
        raise HTTPException(404, "Campaign not found")
    t = Template(**payload.model_dump())
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return t

@app.get("/templates")
async def list_templates(campaign_id: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Template).order_by(Template.created_at.desc())
    if campaign_id:
        q = q.where(Template.campaign_id == campaign_id)
    return (await db.execute(q)).scalars().all()

@app.post("/templates/preview")
async def preview_template(payload: PreviewIn):
    previews = []
    for row in payload.rows[:3]:
        previews.append({
            "input": row,
            "subject": render_template(payload.subject or "", row, payload.fallback_map) if payload.subject else None,
            "body": render_template(payload.template_body, row, payload.fallback_map),
        })
    return {"count": len(previews), "previews": previews}


# ---------- Leads ----------
def _rows_from_csv(content: bytes) -> List[Dict[str, Any]]:
    text = content.decode("utf-8-sig", errors="ignore")
    reader = csv.DictReader(io.StringIO(text))
    return [dict(r) for r in reader]

def _rows_from_xlsx(content: bytes) -> List[Dict[str, Any]]:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(rows[0])]
    out = []
    for r in rows[1:]:
        item = {}
        for i, h in enumerate(headers):
            v = r[i] if i < len(r) else None
            item[h] = v
        # skip fully empty rows
        if any(v not in (None, "") for v in item.values()):
            out.append(item)
    return out

@app.post("/campaigns/{campaign_id}/leads/import")
async def import_leads(campaign_id: str, file: UploadFile = File(...), db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp:
        raise HTTPException(404, "Campaign not found")
    content = await file.read()
    name = (file.filename or "").lower()
    if name.endswith(".csv"):
        rows = _rows_from_csv(content)
    elif name.endswith(".xlsx") or name.endswith(".xlsm") or name.endswith(".xls"):
        rows = _rows_from_xlsx(content)
    else:
        try:
            rows = _rows_from_csv(content)
        except Exception:
            raise HTTPException(400, "Unsupported file type. Upload .csv or .xlsx")

    unique, duplicates = dedupe_rows(rows)
    created = 0
    for row in unique:
        lead = Lead(
            campaign_id=campaign_id,
            raw_phone=None,
            normalized_phone=row.get("_normalized_phone"),
            email=row.get("_normalized_email"),
            raw_columns_json={k: v for k, v in row.items() if not k.startswith("_")},
        )
        for k, v in row.items():
            if k.startswith("_"):
                continue
            lk = k.lower()
            if any(x in lk for x in ["phone", "mobile", "whatsapp", "contact", "number"]) and v:
                lead.raw_phone = str(v)
                break
        db.add(lead)
        await db.flush()
        db.add(Event(lead_id=lead.id, event_type="IMPORTED", channel=camp.channel, payload_json={"source_file": file.filename}))
        created += 1
    await db.commit()
    return {
        "ok": True,
        "campaign_id": campaign_id,
        "filename": file.filename,
        "rows_total": len(rows),
        "imported": created,
        "duplicates_skipped": len(duplicates),
        "duplicate_examples": duplicates[:5],
    }

@app.get("/campaigns/{campaign_id}/leads")
async def list_leads(campaign_id: str, status_color: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Lead).where(Lead.campaign_id == campaign_id).order_by(Lead.created_at.desc())
    if status_color:
        q = q.where(Lead.status_color == status_color.upper())
    return (await db.execute(q)).scalars().all()

@app.patch("/leads/{lead_uid}/lock")
async def set_lead_lock(lead_uid: str, payload: LockIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if not lead:
        raise HTTPException(404, "Lead not found")
    lead.human_lock = payload.human_lock
    if payload.status_color:
        lead.status_color = payload.status_color.upper()
    lead.last_event_at = datetime.now(timezone.utc)
    db.add(Event(lead_id=lead.id, event_type="HUMAN_LOCK", payload_json={"human_lock": payload.human_lock, "status_color": lead.status_color, "note": payload.note}))
    await db.commit()
    return {"ok": True, "lead_uid": lead.lead_uid, "human_lock": lead.human_lock, "status_color": lead.status_color}


# ---------- Send / Reply / Tracking ----------
@app.post("/campaigns/{campaign_id}/send")
async def send_campaign(campaign_id: str, payload: SendIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    camp = await db.get(Campaign, campaign_id)
    if not camp:
        raise HTTPException(404, "Campaign not found")
    tenant = await db.get(Tenant, camp.tenant_id)
    template = await db.get(Template, payload.template_id)
    if not template or template.campaign_id != campaign_id:
        raise HTTPException(404, "Template not found for this campaign")

    # safety: dry_run default true unless confirm=true and dry_run=false
    dry_run = payload.dry_run
    if payload.dry_run is False and payload.confirm is not True:
        # force dry run
        dry_run = True

    leads = (await db.execute(select(Lead).where(Lead.campaign_id == campaign_id).order_by(Lead.created_at.asc()).limit(payload.limit))).scalars().all()
    result = await dispatch_campaign(db, camp, tenant, template, leads, dry_run=dry_run, force=payload.force)
    result["dry_run_effective"] = dry_run
    result["campaign_id"] = campaign_id
    result["template_id"] = payload.template_id
    return result

@app.post("/webhooks/reply")
async def webhook_reply(payload: ReplyIn, db: AsyncSession = Depends(get_db)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == payload.lead_uid))).scalar_one_or_none()
    if not lead:
        raise HTTPException(404, "Lead not found")
    result = await record_reply(db, lead, payload.message, payload.channel)
    return {"ok": True, **result}

@app.get("/t/{lead_uid}/{link_id}")
async def track_click(lead_uid: str, link_id: str, url: str = Query(...), db: AsyncSession = Depends(get_db)):
    lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one_or_none()
    if lead:
        db.add(Event(lead_id=lead.id, event_type="CLICKED", channel=None, payload_json={"link_id": link_id, "url": url}))
        lead.last_event_at = datetime.now(timezone.utc)
        await db.commit()
    # redirect regardless (don't leak internals)
    return RedirectResponse(url=url, status_code=302)


# ---------- Suppression ----------
@app.post("/suppression")
async def add_suppression(payload: SuppressionIn, db: AsyncSession = Depends(get_db), _=Depends(require_api_key)):
    phone = normalize_phone(payload.phone) if payload.phone else None
    email = normalize_email(payload.email) if payload.email else None
    if not phone and not email:
        raise HTTPException(400, "phone or email required")
    if phone:
        exists = (await db.execute(select(Suppression).where(Suppression.normalized_phone == phone))).scalar_one_or_none()
        if not exists:
            db.add(Suppression(normalized_phone=phone, reason=payload.reason))
    if email:
        exists = (await db.execute(select(Suppression).where(Suppression.email == email))).scalar_one_or_none()
        if not exists:
            db.add(Suppression(email=email, reason=payload.reason))
    await db.commit()
    return {"ok": True, "phone": phone, "email": email}

@app.get("/suppression")
async def list_suppression(db: AsyncSession = Depends(get_db)):
    return (await db.execute(select(Suppression).order_by(Suppression.created_at.desc()))).scalars().all()


# ---------- Reports / leakage ----------
@app.get("/campaigns/{campaign_id}/leakage-report")
async def leakage_report(campaign_id: str, format: str = Query("json", pattern="^(json|markdown)$"), db: AsyncSession = Depends(get_db)):
    try:
        report = await compute_leakage(db, campaign_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    if format == "markdown":
        return PlainTextResponse(leakage_markdown(report), media_type="text/markdown")
    return report

@app.get("/campaigns/{campaign_id}/events")
async def list_events(campaign_id: str, db: AsyncSession = Depends(get_db)):
    # join via leads
    lead_ids = (await db.execute(select(Lead.id).where(Lead.campaign_id == campaign_id))).scalars().all()
    if not lead_ids:
        return []
    events = (await db.execute(select(Event).where(Event.lead_id.in_(lead_ids)).order_by(Event.created_at.desc()).limit(500))).scalars().all()
    return events
