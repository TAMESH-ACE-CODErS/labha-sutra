from __future__ import annotations
import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, List
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import Lead, Event, Campaign, Template, Suppression, Tenant
from ..config import settings
from .parser import render_template, detect_intent, normalize_phone, normalize_email, phone_validation_reason
from ..adapters.whatsapp import send_whatsapp, check_whatsapp_exists, probe_whatsapp_gateway, MOCK_DETAIL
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
    sh, sm = [int(x) for x in start.split(":")]
    eh, em = [int(x) for x in end.split(":")]
    now = now_local_hour * 60 + now_local_min
    s = sh * 60 + sm
    e = eh * 60 + em
    if s <= e:
        return s <= now < e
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


def _log_event(db: AsyncSession, lead: Lead, event_type: str, channel: str, idem: str,
               payload: Dict[str, Any], send_result: Dict[str, Any], error_reason: str | None) -> None:
    db.add(Event(
        lead_id=lead.id,
        event_type=event_type,
        channel=channel,
        idempotency_key=idem,
        payload_json={
            "request": payload,
            "response": send_result,
            "error_reason": error_reason,
            "event_type": event_type,
        },
    ))
    lead.last_event_at = _now()


async def dispatch_campaign(
    db: AsyncSession,
    campaign: Campaign,
    tenant: Tenant,
    template: Template,
    leads: List[Lead],
    dry_run: bool = True,
    force: bool = False,
    check_whatsapp: bool = True,
) -> Dict[str, Any]:
    results = {
        "attempted": 0, "sent": 0, "mock_sent": 0, "dry_run": 0, "skipped": 0, "failed": 0,
        "invalid_phone_count": 0, "not_on_whatsapp_count": 0,
        "details": [],
    }
    sender = CHANNEL_SENDERS.get(template.channel)
    is_draft_channel = template.channel in DRAFT_ONLY_CHANNELS
    if not sender and not is_draft_channel:
        raise ValueError(f"Unsupported channel: {template.channel}")

    wa_gw = await probe_whatsapp_gateway()
    results["gateway_mode"] = wa_gw["mode"] if template.channel == "WHATSAPP" else "N/A"
    results["gateway_detail"] = wa_gw["detail"] if template.channel == "WHATSAPP" else ""

    now_utc = _now()
    ist_minutes = (now_utc.hour * 60 + now_utc.minute + 330) % (24 * 60)
    ist_h, ist_m = divmod(ist_minutes, 60)
    quiet = is_quiet_hours(ist_h, ist_m, tenant.quiet_hours_start, tenant.quiet_hours_end)
    if quiet and not dry_run and not force:
        return {**results, "skipped": len(leads), "blocked": "quiet_hours",
                "local_time_ist": f"{ist_h:02d}:{ist_m:02d}"}

    today = now_utc.date().isoformat()
    for lead in leads:
        reason = None
        suppressed = await is_suppressed(db, lead.normalized_phone, lead.email)
        if lead.human_lock:
            reason = "human_lock"
        elif lead.status_color == "RED":
            reason = "status_red"
        elif suppressed:
            reason = "suppressed"
        else:
            count = await lead_send_count(db, lead.id, campaign.id)
            if count >= campaign.max_per_contact:
                reason = "max_per_contact_reached"

        if reason:
            results["skipped"] += 1
            results["details"].append({"lead_uid": lead.lead_uid, "status": "skipped", "reason": reason,
                                       "error_reason": reason.upper()})
            continue

        idem = make_idempotency_key(lead.id, campaign.id, template.channel, template.id, today)
        existing = await db.execute(select(Event).where(Event.idempotency_key == idem).limit(1))
        if existing.scalar_one_or_none():
            results["skipped"] += 1
            results["details"].append({"lead_uid": lead.lead_uid, "status": "skipped",
                                       "reason": "duplicate_idempotency", "error_reason": "DUPLICATE_IDEMPOTENCY"})
            continue

        ownership = (campaign.column_ownership_json or {}) if hasattr(campaign, 'column_ownership_json') else {}
        safe_row = dict(lead.raw_columns_json or {})
        body = render_template(template.body_template, safe_row, template.fallback_map or {})
        subject = render_template(template.subject or "", safe_row, template.fallback_map or {}) if template.subject else None

        payload = {
            "to_phone": lead.normalized_phone or lead.raw_phone,
            "to_email": lead.email,
            "subject": subject,
            "body": body,
            "media_url": template.media_url,
            "cta_links": template.cta_links or [],
        }

        results["attempted"] += 1
        try:
            # Strict phone validation BEFORE any send or dry-run completion
            if template.channel in {"WHATSAPP", "SMS"}:
                valid_phone = normalize_phone(lead.normalized_phone or lead.raw_phone)
                if not valid_phone:
                    err = phone_validation_reason(lead.normalized_phone or lead.raw_phone) or "INVALID_PHONE"
                    results["invalid_phone_count"] += 1
                    send_result = {"status": "invalid_phone", "provider": "none", "delivered": False}
                    _log_event(db, lead, "INVALID_PHONE", template.channel, idem, payload, send_result, err)
                    results["details"].append({"lead_uid": lead.lead_uid, "status": "INVALID_PHONE",
                                               "error_reason": err})
                    continue
                payload["to_phone"] = valid_phone
            elif template.channel == "EMAIL" and not normalize_email(lead.email):
                err = "FAILED: INVALID_EMAIL — valid email required"
                results["failed"] += 1
                send_result = {"status": "failed", "provider": "none", "delivered": False}
                _log_event(db, lead, "FAILED", template.channel, idem, payload, send_result, err)
                results["details"].append({"lead_uid": lead.lead_uid, "status": "FAILED", "error_reason": err})
                continue

            if template.channel in DRAFT_ONLY_CHANNELS:
                event_type = "DRY_RUN"
                error_reason = "DRY_RUN: Draft-only channel (e.g. WhatsApp Channel). No auto-posting."
                send_result = {"status": "draft", "provider": "none", "delivered": False, "detail": error_reason}
                results["dry_run"] += 1
            elif dry_run:
                event_type = "DRY_RUN"
                error_reason = "DRY_RUN: Simulation only — no network send"
                send_result = {"status": "dry_run", "provider": "none", "delivered": False, "detail": error_reason}
                results["dry_run"] += 1
            else:
                # Live send: optional WhatsApp registration check on live gateways
                if (template.channel == "WHATSAPP" and check_whatsapp and settings.whatsapp_check_exists
                        and wa_gw["mode"] == "LIVE"):
                    exists_res = await check_whatsapp_exists(payload["to_phone"])
                    if exists_res.get("checked") and exists_res.get("exists") is False:
                        err = "NOT_ON_WHATSAPP: " + (exists_res.get("detail") or "Number is not registered on WhatsApp")
                        results["not_on_whatsapp_count"] += 1
                        send_result = {"status": "not_on_whatsapp", "provider": wa_gw["provider"],
                                       "delivered": False, "check": exists_res}
                        _log_event(db, lead, "NOT_ON_WHATSAPP", template.channel, idem, payload, send_result, err)
                        results["details"].append({"lead_uid": lead.lead_uid, "status": "NOT_ON_WHATSAPP",
                                                   "error_reason": err})
                        continue

                send_result = await sender(payload)
                event_type = send_result.get("event_type") or ("SENT" if send_result.get("ok") else "FAILED")
                if event_type == "MOCK_SENT":
                    results["mock_sent"] += 1
                elif event_type == "SENT":
                    results["sent"] += 1
                else:
                    results["failed"] += 1
                error_reason = send_result.get("error_reason") or (
                    None if event_type == "SENT" else "FAILED: " + str(send_result.get("error") or "Gateway rejected send")
                )

            _log_event(db, lead, event_type, template.channel, idem, payload, send_result, error_reason)
            results["details"].append({
                "lead_uid": lead.lead_uid, "status": event_type, "channel": template.channel,
                "error_reason": error_reason,
            })
        except Exception as e:
            results["failed"] += 1
            err = f"FAILED: {type(e).__name__}: {e}"
            _log_event(db, lead, "FAILED", template.channel, idem, payload,
                       {"status": "failed", "provider": "none", "delivered": False}, err)
            results["details"].append({"lead_uid": lead.lead_uid, "status": "FAILED", "error_reason": err})

    await db.commit()
    return results


async def record_reply(db: AsyncSession, lead: Lead, message: str, channel: str = "WHATSAPP") -> Dict[str, Any]:
    intent = detect_intent(message)
    color = lead.status_color
    human_lock = lead.human_lock
    if intent == "opt_out":
        color = "RED"
        human_lock = True
        if lead.normalized_phone:
            exists = await db.execute(select(Suppression).where(Suppression.normalized_phone == lead.normalized_phone))
            if not exists.scalar_one_or_none():
                db.add(Suppression(normalized_phone=lead.normalized_phone, reason="opt_out_reply"))
        if lead.email:
            exists = await db.execute(select(Suppression).where(Suppression.email == lead.email))
            if not exists.scalar_one_or_none():
                db.add(Suppression(email=lead.email, reason="opt_out_reply"))
    elif intent in ("pricing_interest", "demo_requested", "high_priority", "positive", "info_requested"):
        color = "GREEN"
        human_lock = True
    elif intent == "future_followup":
        color = "YELLOW"

    ev = Event(lead_id=lead.id, event_type="REPLIED", channel=channel, payload_json={"message": message, "intent": intent})
    db.add(ev)
    lead.status_color = color
    lead.human_lock = human_lock
    lead.last_event_at = _now()
    await db.commit()
    return {"lead_uid": lead.lead_uid, "intent": intent, "status_color": color, "human_lock": human_lock}
