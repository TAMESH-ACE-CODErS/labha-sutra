from __future__ import annotations
import hashlib
import json
from datetime import datetime, timezone, time
from typing import Any, Dict, List, Optional
from sqlalchemy import select, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import Lead, Event, Campaign, Template, Suppression, Tenant
from .ownership import can_bot_write
from ..config import settings
from .parser import render_template, detect_intent
from ..adapters.whatsapp import send_whatsapp
from ..adapters.email_smtp import send_email
from ..adapters.sms_stub import send_sms

CHANNEL_SENDERS = {
    "WHATSAPP": send_whatsapp,
    "EMAIL": send_email,
    "SMS": send_sms,
}

DRAFT_ONLY_CHANNELS = {"WHATSAPP_CHANNEL"}


def _now():
    return datetime.now(timezone.utc)


def make_idempotency_key(lead_id: str, campaign_id: str, channel: str, template_id: str, day: str) -> str:
    raw = f"{lead_id}|{campaign_id}|{channel}|{template_id}|{day}"
    return hashlib.sha256(raw.encode()).hexdigest()[:48]


def is_quiet_hours(now_local_hour: int, now_local_min: int, start: str, end: str) -> bool:
    # quiet if within [start, 24:00) U (00:00, end)
    sh, sm = [int(x) for x in start.split(":")]
    eh, em = [int(x) for x in end.split(":")]
    now = now_local_hour * 60 + now_local_min
    s = sh * 60 + sm
    e = eh * 60 + em
    if s <= e:
        return s <= now < e
    # crosses midnight (e.g. 21:30 -> 09:30)
    return now >= s or now < e


async def is_suppressed(db: AsyncSession, phone: str | None, email: str | None) -> bool:
    conds = []
    if phone:
        conds.append(Suppression.normalized_phone == phone)
    if email:
        conds.append(Suppression.email == email)
    if not conds:
        return False
    q = await db.execute(select(Suppression).where(or_(*conds)).limit(1))
    return q.scalar_one_or_none() is not None


async def lead_send_count(db: AsyncSession, lead_id: str, campaign_id: str) -> int:
    q = await db.execute(
        select(func.count(Event.id)).where(
            Event.lead_id == lead_id,
            Event.event_type.in_(["SENT", "DRY_RUN", "ATTEMPTED"]),
        )
    )
    return int(q.scalar() or 0)


async def dispatch_campaign(
    db: AsyncSession,
    campaign: Campaign,
    tenant: Tenant,
    template: Template,
    leads: List[Lead],
    dry_run: bool = True,
    force: bool = False,
) -> Dict[str, Any]:
    results = {"attempted": 0, "sent": 0, "dry_run": 0, "skipped": 0, "failed": 0, "details": []}
    sender = CHANNEL_SENDERS.get(template.channel)
    is_draft_channel = template.channel in DRAFT_ONLY_CHANNELS
    if not sender and not is_draft_channel:
        raise ValueError(f"Unsupported channel: {template.channel}")

    # quiet hours check (IST approximation using UTC+5:30)
    now_utc = _now()
    # simple fixed offset for IST
    ist_minutes = (now_utc.hour * 60 + now_utc.minute + 330) % (24 * 60)
    ist_h, ist_m = divmod(ist_minutes, 60)
    quiet = is_quiet_hours(ist_h, ist_m, tenant.quiet_hours_start, tenant.quiet_hours_end)
    if quiet and not dry_run and not force:
        return {"attempted": 0, "sent": 0, "dry_run": 0, "skipped": len(leads), "failed": 0,
                "details": [], "blocked": "quiet_hours", "local_time_ist": f"{ist_h:02d}:{ist_m:02d}"}

    today = now_utc.date().isoformat()
    for lead in leads:
        reason = None
        if lead.human_lock:
            reason = "human_lock"
        elif lead.status_color == "RED":
            reason = "status_red"
        elif await is_suppressed(db, lead.normalized_phone, lead.email):
            reason = "suppressed"
        else:
            count = await lead_send_count(db, lead.id, campaign.id)
            if count >= campaign.max_per_contact:
                reason = "max_per_contact_reached"

        if reason:
            results["skipped"] += 1
            results["details"].append({"lead_uid": lead.lead_uid, "status": "skipped", "reason": reason})
            continue

        idem = make_idempotency_key(lead.id, campaign.id, template.channel, template.id, today)
        existing = await db.execute(select(Event).where(Event.idempotency_key == idem).limit(1))
        if existing.scalar_one_or_none():
            results["skipped"] += 1
            results["details"].append({"lead_uid": lead.lead_uid, "status": "skipped", "reason": "duplicate_idempotency"})
            continue

        # ownership enforcement: USER columns are never overwritten by bot; BOTH respects human_lock
        ownership = (campaign.column_ownership_json or {}) if hasattr(campaign, 'column_ownership_json') else {}
        safe_row = {}
        for k, v in (lead.raw_columns_json or {}).items():
            safe_row[k] = v
        # do not inject bot-owned computed values into message context except safe ones; rendering uses row values
        body = render_template(template.body_template, safe_row, template.fallback_map or {})
        subject = render_template(template.subject or "", safe_row, template.fallback_map or {}) if template.subject else None

        payload = {
            "to_phone": lead.normalized_phone,
            "to_email": lead.email,
            "subject": subject,
            "body": body,
            "media_url": template.media_url,
            "cta_links": template.cta_links or [],
        }

        results["attempted"] += 1
        try:
            if template.channel in DRAFT_ONLY_CHANNELS:
                send_result = {"status": "draft", "provider": "none", "detail": "Draft-only channel (e.g. WhatsApp Channel). No auto-posting."}
                event_type = "DRY_RUN"
                results["dry_run"] += 1
            elif dry_run:
                send_result = {"status": "dry_run", "provider": "none", "detail": "Dry-run: no message sent"}
                event_type = "DRY_RUN"
                results["dry_run"] += 1
            else:
                send_result = await sender(payload)
                event_type = "SENT" if send_result.get("ok") else "FAILED"
                if send_result.get("ok"):
                    results["sent"] += 1
                else:
                    results["failed"] += 1

            ev = Event(
                lead_id=lead.id,
                event_type=event_type,
                channel=template.channel,
                idempotency_key=idem,
                payload_json={"request": payload, "response": send_result, "ownership": ownership},
            )
            db.add(ev)
            lead.last_event_at = _now()
            await db.flush()
            results["details"].append({"lead_uid": lead.lead_uid, "status": event_type.lower(), "channel": template.channel})
        except Exception as e:
            results["failed"] += 1
            ev = Event(
                lead_id=lead.id,
                event_type="FAILED",
                channel=template.channel,
                idempotency_key=idem,
                payload_json={"request": payload, "error": str(e)},
            )
            db.add(ev)
            await db.flush()
            results["details"].append({"lead_uid": lead.lead_uid, "status": "failed", "error": str(e)})

    await db.commit()
    return results


async def record_reply(db: AsyncSession, lead: Lead, message: str, channel: str = "WHATSAPP") -> Dict[str, Any]:
    intent = detect_intent(message)
    # map intent to color/status suggestions
    color = lead.status_color
    human_lock = lead.human_lock
    if intent == "opt_out":
        color = "RED"
        human_lock = True
        # auto-suppress
        if lead.normalized_phone:
            exists = await db.execute(select(Suppression).where(Suppression.normalized_phone == lead.normalized_phone))
            if not exists.scalar_one_or_none():
                db.add(Suppression(normalized_phone=lead.normalized_phone, reason="opt_out_reply"))
        if lead.email:
            exists = await db.execute(select(Suppression).where(Suppression.email == lead.email))
            if not exists.scalar_one_or_none():
                db.add(Suppression(email=lead.email, reason="opt_out_reply"))
    elif intent in ("pricing_interest", "demo_requested", "high_priority", "positive", "info_requested"):
        color = "GREEN"  # needs human attention / hot
        human_lock = True
    elif intent == "future_followup":
        color = "YELLOW"
    # "other" leaves as-is

    ev = Event(lead_id=lead.id, event_type="REPLIED", channel=channel, payload_json={"message": message, "intent": intent})
    db.add(ev)
    lead.status_color = color
    lead.human_lock = human_lock
    lead.last_event_at = _now()
    await db.commit()
    return {"lead_uid": lead.lead_uid, "intent": intent, "status_color": color, "human_lock": human_lock}
