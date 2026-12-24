from __future__ import annotations
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import Alert, Event, Lead
from ..adapters.email_sender import send_email
from ..adapters.whatsapp import probe_whatsapp_gateway, send_whatsapp

OPERATOR_NAMES = ("Tamesh", "Pratham", "Unassigned")


def _now():
    return datetime.now(timezone.utc)


def lead_display_name(lead: Lead | None) -> str:
    if lead is None:
        return "unknown lead"
    cols = getattr(lead, "raw_columns_json", None) or {}
    return str(cols.get("Name") or cols.get("name") or cols.get("Company") or cols.get("company") or lead.lead_uid)


def operator_phones() -> List[Tuple[str, str]]:
    out = []
    for name, phone in (("Tamesh", settings.operator_tamesh_phone), ("Pratham", settings.operator_pratham_phone)):
        p = (phone or "").strip()
        if p:
            out.append((name, p))
    return out


def operator_emails() -> List[str]:
    return [e.strip() for e in (settings.operator_alert_emails or "").split(",") if "@" in e]


def _mask_phone(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit())
    return f"•••{digits[-4:]}" if len(digits) >= 4 else "•••"


async def _notify(db: AsyncSession, alert: Alert) -> None:
    """Best-effort operator notification. WAHA-down alerts skip WhatsApp (it is down)."""
    msg = (f"Labha Sutra alert: {alert.title}\n{alert.detail}\n"
           f"Open: http://localhost:8000/dashboard (Step 3 leads / Step 4 tracking)")
    channels: List[str] = []
    if alert.alert_type != "WAHA_DOWN":
        for _name, phone in operator_phones():
            try:
                res = await send_whatsapp({"to_phone": phone, "body": msg})
            except Exception:
                res = {}
            if res.get("ok") or res.get("event_type") == "SENT":
                channels.append(f"whatsapp:{_mask_phone(phone)}")
    for em in operator_emails():
        try:
            res = await send_email({"to_email": em, "subject": f"[Labha Sutra] {alert.title}", "body": msg})
        except Exception:
            res = {}
        if res.get("ok"):
            channels.append(f"email:{em}")
    alert.channels_sent = channels


async def create_alert(db: AsyncSession, *, alert_type: str, dedupe_key: str, title: str,
                       detail: str = "", severity: str = "high", lead_id: str | None = None,
                       campaign_id: str | None = None, owner: str | None = None) -> Tuple[Alert, bool]:
    """Insert unless dedupe_key exists. Returns (alert, created). Caller commits."""
    existing = (await db.execute(select(Alert).where(Alert.dedupe_key == dedupe_key))).scalar_one_or_none()
    if existing:
        return existing, False
    row = Alert(alert_type=alert_type, dedupe_key=dedupe_key, title=title, detail=detail[:2000],
                severity=severity, lead_id=lead_id, campaign_id=campaign_id, assigned_owner=owner)
    db.add(row)
    await db.flush()
    try:
        await _notify(db, row)
    except Exception:
        pass
    await db.flush()
    return row, True


def _aware(dt) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def maybe_delivery_failure_alert(db: AsyncSession, lead: Lead) -> Alert | None:
    """Alert once per day when a lead's failed sends in 24h reach the threshold."""
    since = _now() - timedelta(hours=24)
    rows = (await db.execute(select(Event.created_at).where(
        Event.lead_id == lead.id, Event.event_type == "FAILED").order_by(Event.created_at.desc()).limit(20))).scalars().all()
    recent = [r for r in rows if (_aware(r) or since) >= since]
    if len(recent) < int(settings.alert_fail_threshold or 3):
        return None
    alert, _created = await create_alert(
        db, alert_type="DELIVERY_FAILED_REPEAT", dedupe_key=f"delivery_fail:{lead.id}:{_now().date().isoformat()}",
        title=f"Repeated delivery failures: {lead_display_name(lead)}",
        detail=f"{len(recent)} failed sends in the last 24h. Check the number/gateway before retrying.",
        lead_id=lead.id, campaign_id=lead.campaign_id,
        owner=lead.owner if getattr(lead, "owner", None) not in (None, "Unassigned") else None)
    return alert


async def run_operator_checks(db: AsyncSession) -> Dict[str, Any]:
    """Periodic scanner: HOT SLA breaches, WAHA down/up transitions, repeat delivery failures."""
    created = resolved = 0
    now = _now()

    # WAHA down/up
    try:
        gw = await probe_whatsapp_gateway()
        live = gw.get("mode") == "LIVE"
        gw_detail = gw.get("detail") or ""
    except Exception as e:
        live, gw_detail = False, f"{type(e).__name__}: {e}"
    open_waha = (await db.execute(select(Alert).where(
        Alert.alert_type == "WAHA_DOWN", Alert.status == "OPEN"))).scalars().all()
    if not live and not open_waha:
        _a, was_created = await create_alert(
            db, alert_type="WAHA_DOWN", dedupe_key=f"waha_down:{now.date().isoformat()}:{now.hour}",
            title="WhatsApp gateway is down", detail=f"WAHA probe: {gw_detail}", severity="high")
        created += int(was_created)
    elif live and open_waha:
        for a in open_waha:
            a.status = "RESOLVED"; a.resolved_at = now; resolved += 1

    # HOT SLA breaches (unhandled + not human-locked)
    cutoff = now - timedelta(hours=float(settings.hot_sla_hours or 2))
    hot = (await db.execute(select(Lead).where(
        Lead.tier == "HOT", Lead.human_lock.is_(False), Lead.intervention_handled_at.is_(None)))).scalars().all()
    for lead in hot:
        ref = _aware(lead.scored_at or lead.last_event_at or lead.created_at)
        if ref is None or ref > cutoff:
            continue
        _a, was_created = await create_alert(
            db, alert_type="HOT_SLA_BREACH", dedupe_key=f"hot_sla:{lead.id}:{now.date().isoformat()}",
            title=f"HOT lead waiting (>{settings.hot_sla_hours}h): {lead_display_name(lead)}",
            detail=f"Score {lead.score}. {lead.suggested_next_action or 'Follow up now.'} "
                   f"Reason: {lead.score_reason or ''}",
            lead_id=lead.id, campaign_id=lead.campaign_id,
            owner=lead.owner if lead.owner != "Unassigned" else None)
        created += int(was_created)

    # Repeat delivery failures (last 24h)
    since = now - timedelta(hours=24)
    failed_rows = (await db.execute(select(Event.lead_id, Event.created_at).where(
        Event.event_type == "FAILED").order_by(Event.created_at.desc()).limit(500))).all()
    per_lead: Dict[str, int] = {}
    for lead_id, created_at in failed_rows:
        if (_aware(created_at) or since) >= since and lead_id:
            per_lead[lead_id] = per_lead.get(lead_id, 0) + 1
    for lead_id, cnt in per_lead.items():
        if cnt >= int(settings.alert_fail_threshold or 3):
            lead = await db.get(Lead, lead_id)
            if lead:
                before = await db.execute(select(Alert.id).where(
                    Alert.dedupe_key == f"delivery_fail:{lead.id}:{now.date().isoformat()}")).scalar_one_or_none()
                await maybe_delivery_failure_alert(db, lead)
                if not before:
                    created += 1

    await db.commit()
    return {"created": created, "resolved": resolved, "checked_at": now.isoformat()}
