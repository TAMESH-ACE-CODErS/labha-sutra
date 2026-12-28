"""Module 3: follow-up/status tracker, .ics invites and paced polite reminders."""
from __future__ import annotations
import asyncio, random
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import AppSetting, SendLog, Tracker, TRACKER_TRANSITIONS
from .parser import render_template, normalize_phone, normalize_email, phone_validation_reason
from .runtime_settings import get_send_interval
from .sending_policy import daily_sent, effective_email_cap, increment_daily, sender_key_for
from .dispatcher import CHANNEL_SENDERS, is_quiet_hours, is_suppressed


def _ics_escape(s: Any) -> str:
    return str(s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def build_ics(tracker: Tracker, duration_min: int = 30) -> str:
    """RFC 5545 calendar invite with operator and client attendees."""
    start = tracker.appointment_at or (datetime.now(timezone.utc) + timedelta(days=1))
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    end = start + timedelta(minutes=max(5, int(duration_min)))
    fmt = lambda d: d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    alert_emails = [e.strip() for e in (settings.operator_alert_emails or "").split(",") if "@" in e]
    organizer = alert_emails[0] if alert_emails else "ops@erster-mond.local"
    owner_phone = (settings.operator_tamesh_phone if "Tamesh" in (tracker.owner or "") else
                   settings.operator_pratham_phone if "Pratham" in (tracker.owner or "") else "")
    attendees = []
    if owner_phone:
        attendees.append(f"ATTENDEE;CN={_ics_escape(tracker.owner)};ROLE=REQ-PARTICIPANT:uri:whatsapp:{owner_phone}")
    if tracker.email:
        attendees.append(f"ATTENDEE;CN={_ics_escape(tracker.name)};ROLE=REQ-PARTICIPANT:mailto:{tracker.email}")
    elif tracker.normalized_phone:
        attendees.append(f"ATTENDEE;CN={_ics_escape(tracker.name)};ROLE=REQ-PARTICIPANT:uri:whatsapp:{tracker.normalized_phone}")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Erster Mond//Labha Sutra//EN",
        "CALSCALE:GREGORIAN", "METHOD:REQUEST", "BEGIN:VEVENT",
        f"UID:{tracker.ics_uid}@labha-sutra.local",
        f"DTSTAMP:{fmt(datetime.now(timezone.utc))}",
        f"DTSTART:{fmt(start)}", f"DTEND:{fmt(end)}",
        f"SUMMARY:{_ics_escape('Labha Sutra follow-up: ' + tracker.name)}",
        f"DESCRIPTION:{_ics_escape('Status: ' + tracker.status + '\\n' + (tracker.notes or '') + ('\\nForm: ' + tracker.form_url if tracker.form_url else ''))}",
        f"ORGANIZER;CN=Erster Mond:mailto:{organizer}",
        *attendees,
        "STATUS:CONFIRMED", "END:VEVENT", "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


def can_transition(current: str, target: str) -> bool:
    return target in TRACKER_TRANSITIONS.get(current, set())


def default_reminder_body(tracker: Tracker) -> str:
    return render_template(
        "Hi [Name], a quick follow-up from Erster Mond on your [Status] request. "
        + (f"Form: {tracker.form_url}. " if tracker.form_url else "")
        + "Reply STOP if you prefer no further follow-ups.",
        {"Name": tracker.name, "Status": tracker.status.replace("_", " ").lower()},
        {"Name": "there", "Status": "update"},
    )


def quiet_hours_now() -> bool:
    try:
        tz = ZoneInfo(settings.default_timezone or "Asia/Kolkata")
    except Exception:
        tz = timezone.utc
    now = datetime.now(tz)
    return is_quiet_hours(now.hour, now.minute, settings.quiet_hours_start, settings.quiet_hours_end)


async def get_module1_allowlist(db: AsyncSession) -> List[Dict[str, Any]]:
    row = (await db.execute(select(AppSetting).where(AppSetting.key == "module1_test_allowlist"))).scalar_one_or_none()
    try:
        import json, uuid
        data = json.loads(row.value) if row and row.value else []
        out = []
        for x in data:
            if not isinstance(x, dict):
                continue
            phone = normalize_phone(str(x.get("phone") or ""))
            email = normalize_email(str(x.get("email") or ""))
            if not phone and not email:
                continue
            out.append({
                "id": str(x.get("id") or uuid.uuid4().hex[:12]),
                "name": str(x.get("name") or "Test Lead")[:120],
                "phone": phone or "",
                "email": email or "",
            })
        return out
    except Exception:
        return []


async def set_module1_allowlist(db: AsyncSession, contacts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    import json, uuid
    if len(contacts) > 50:
        raise ValueError("Testing sandbox allows at most 50 contacts.")
    clean = []
    seen = set()
    for c in contacts:
        raw_phone = str(c.get("phone") or "").strip()
        phone = normalize_phone(raw_phone) if raw_phone else ""
        if raw_phone and not phone:
            raise ValueError(phone_validation_reason(raw_phone) or "Invalid phone")
        email = normalize_email(str(c.get("email") or ""))
        name = str(c.get("name") or "Test Lead").strip()[:120] or "Test Lead"
        if not phone and not email:
            raise ValueError("Each test contact needs a phone or email.")
        key = phone or f"email:{email}"
        if key in seen:
            continue
        seen.add(key)
        clean.append({"id": str(c.get("id") or uuid.uuid4().hex[:12]), "name": name, "phone": phone, "email": email})
    row = (await db.execute(select(AppSetting).where(AppSetting.key == "module1_test_allowlist"))).scalar_one_or_none()
    if row is None:
        db.add(AppSetting(key="module1_test_allowlist", value=json.dumps(clean)))
    else:
        row.value = json.dumps(clean)
    await db.commit()
    return clean


async def send_tracker_reminders(
    db: AsyncSession, tracker_ids: List[str], dry_run: bool = True, confirm: bool = False,
    progress: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Paced reminders reusing the exact outreach intervals, caps, quiet hours and STOP gate."""
    if not dry_run and not confirm:
        dry_run = True
    rows = (await db.execute(select(Tracker).where(Tracker.id.in_(tracker_ids)))).scalars().all()
    by_id = {t.id: t for t in rows}
    trackers = [by_id[i] for i in tracker_ids if i in by_id]
    channel = "EMAIL" if (trackers and trackers[0].reminder_channel.upper() == "EMAIL") else "WHATSAPP"
    interval = await get_send_interval(db, channel)
    sender = CHANNEL_SENDERS.get(channel)
    if not sender:
        raise ValueError(f"Unsupported channel: {channel}")
    sender_key = sender_key_for(channel)
    cap = await effective_email_cap(db) if channel == "EMAIL" else 10 ** 6
    sent_today = await daily_sent(db, channel, sender_key)
    results = {"dry_run_effective": dry_run, "channel": channel, "send_interval": interval,
               "skipped": 0, "sent": 0, "failed": 0, "details": []}
    sent_live = 0
    for t in trackers:
        if t.stopped or t.status == "OPTED_OUT" or await is_suppressed(db, t.normalized_phone, t.email):
            results["skipped"] += 1
            results["details"].append({"tracker_id": t.id, "status": "SKIPPED_OPT_OUT"})
            continue
        if not dry_run and quiet_hours_now():
            results["skipped"] += 1
            results["details"].append({"tracker_id": t.id, "status": "SKIPPED_QUIET_HOURS"})
            continue
        body = default_reminder_body(t)
        to_email = normalize_email(t.email or "") if channel == "EMAIL" else None
        if channel == "EMAIL" and not to_email:
            results["skipped"] += 1
            results["details"].append({"tracker_id": t.id, "status": "SKIPPED_NO_EMAIL"})
            continue
        delay_applied_sec = 0
        if not dry_run and sent_live > 0:
            delay_applied_sec = int(random.randint(interval["min_delay_sec"], interval["max_delay_sec"]))
            if progress is not None:
                progress.update({"waiting": True, "next_delay_sec": delay_applied_sec,
                                 "next_send_at": datetime.now(timezone.utc).timestamp() + delay_applied_sec,
                                 "sent_live": sent_live, "total": len(trackers)})
            await asyncio.sleep(delay_applied_sec)
            if progress is not None:
                progress.update({"waiting": False, "next_delay_sec": None, "next_send_at": None})
        if dry_run:
            status = "DRY_RUN"
            detail = {"tracker_id": t.id, "status": status, "body": body, "delay_applied_sec": 0,
                      "to": to_email or t.normalized_phone}
        else:
            if channel == "EMAIL" and sent_today >= cap:
                results["skipped"] += 1
                results["details"].append({"tracker_id": t.id, "status": "SKIPPED_DAILY_CAP"})
                continue
            payload = {"to_email": to_email, "subject": "Follow-up from Erster Mond", "body": body} if channel == "EMAIL" \
                else {"to_phone": t.normalized_phone, "body": body}
            try:
                res = await sender(payload)
                ok = bool(res.get("ok"))
                status = res.get("event_type") or ("SENT" if ok else "FAILED")
                db.add(SendLog(template_name="Tracker reminder", channel=channel, dry_run=False,
                               status=status, delay_applied_sec=delay_applied_sec,
                               error_reason=None if ok else str(res.get("error") or "Gateway rejected")))
                await db.commit()
                if ok:
                    sent_today += 1
                    await increment_daily(db, channel, sender_key, None)
                    sent_live += 1
                    results["sent"] += 1
                    t.reminder_at = None
                    await db.commit()
                else:
                    results["failed"] += 1
                detail = {"tracker_id": t.id, "status": status, "delay_applied_sec": delay_applied_sec,
                          "provider_response": res}
            except Exception as e:
                results["failed"] += 1
                status = "FAILED"
                db.add(SendLog(template_name="Tracker reminder", channel=channel, dry_run=False,
                               status=status, delay_applied_sec=delay_applied_sec, error_reason=str(e)[:490]))
                await db.commit()
                detail = {"tracker_id": t.id, "status": status, "delay_applied_sec": delay_applied_sec, "error": str(e)}
        results["details"].append(detail)
    return results
