from __future__ import annotations
from datetime import date, datetime, timezone
from typing import Any, Dict
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..adapters.email_sender import PROVIDER_LABELS, active_email_provider
from ..models import Campaign, Lead, SendDailyTotal, Suppression, Template, Tenant
from .spam_lint import lint_template
from .runtime_settings import get_all_send_intervals, get_send_interval, estimate_batch_duration_sec


def _tz(name: str | None):
    try:
        return ZoneInfo(name or settings.default_timezone)
    except Exception:
        return timezone.utc


def today_for(tz_name: str | None = None) -> date:
    return datetime.now(_tz(tz_name)).date()


def sender_key_for(channel: str, tenant: Tenant | None = None) -> str:
    ch = (channel or "").upper()
    if ch == "EMAIL":
        if active_email_provider() == "resend":
            return (settings.resend_from_email or "").strip() or "resend-unconfigured"
        return settings.gmail_smtp_user or "platform-smtp"
    if ch == "WHATSAPP":
        session = (getattr(tenant, "waha_session", None) or settings.waha_session or "default")
        return f"waha:{session}"
    return ch.lower() or "default"


async def daily_sent(db: AsyncSession, channel: str, sender_key: str | None = None,
                     tenant_id: str | None = None, day: date | None = None) -> int:
    """Total live sends for a sender on a day (all tenants summed unless tenant_id given)."""
    if sender_key is None:
        sender_key = sender_key_for(channel)
    day_str = (day or today_for()).isoformat()
    q = (select(func.coalesce(func.sum(SendDailyTotal.sent_count), 0))
         .where(SendDailyTotal.day == day_str,
                SendDailyTotal.channel == channel.upper(),
                SendDailyTotal.sender_key == sender_key))
    if tenant_id is not None:
        q = q.where(SendDailyTotal.tenant_id == tenant_id)
    return int((await db.execute(q)).scalar() or 0)


async def increment_daily(db: AsyncSession, channel: str, sender_key: str, tenant_id: str | None,
                          day: date | None = None) -> None:
    day_str = (day or today_for()).isoformat()
    row = (await db.execute(select(SendDailyTotal).where(
        SendDailyTotal.day == day_str,
        SendDailyTotal.channel == channel.upper(),
        SendDailyTotal.sender_key == sender_key,
        SendDailyTotal.tenant_id == tenant_id,
    ))).scalar_one_or_none()
    if row is None:
        db.add(SendDailyTotal(day=day_str, channel=channel.upper(), sender_key=sender_key,
                              tenant_id=tenant_id, sent_count=1))
    else:
        row.sent_count = int(row.sent_count or 0) + 1
    await db.flush()


def _parse_day(value: str | None) -> date | None:
    try:
        return date.fromisoformat(str(value).strip()[:10]) if value else None
    except Exception:
        return None


async def effective_email_cap(db: AsyncSession, tenant: Tenant | None = None):
    """(effective_daily_cap, warmup_info) honouring warm-up ramp-up when enabled."""
    base = int(settings.email_daily_cap)
    today = today_for(getattr(tenant, "timezone", None))
    if not settings.email_warmup_mode:
        return base, {"enabled": False, "stage": "full", "day_index": None, "anchor": None}
    anchor = _parse_day(settings.email_warmup_start_date)
    if anchor is None:
        sender = sender_key_for("EMAIL")
        earliest = (await db.execute(select(func.min(SendDailyTotal.day)).where(
            SendDailyTotal.channel == "EMAIL", SendDailyTotal.sender_key == sender))).scalar()
        anchor = _parse_day(earliest) or today
    idx = max((today - anchor).days, 0)
    if idx < 7:
        eff, stage = min(5, base), "warmup_week_1"
    elif idx < 14:
        eff, stage = min(15, base), "warmup_week_2"
    else:
        eff, stage = base, "full"
    return eff, {"enabled": True, "stage": stage, "day_index": idx, "anchor": anchor.isoformat()}


async def policy_payload(db: AsyncSession, tenant: Tenant | None = None) -> Dict[str, Any]:
    """Current safe-sending usage + warnings, used by /health and /sending/policy."""
    today = today_for(getattr(tenant, "timezone", None))
    email_sender = sender_key_for("EMAIL")
    email_sent = await daily_sent(db, "EMAIL", email_sender, None, today)
    eff_cap, warmup = await effective_email_cap(db, tenant)
    wa_sender = sender_key_for("WHATSAPP", tenant)
    wa_sent = await daily_sent(db, "WHATSAPP", wa_sender, None, today)
    supp_count = int((await db.execute(select(func.count(Suppression.id)))).scalar() or 0)

    warnings = []
    if email_sent >= eff_cap:
        warnings.append(f"Email daily cap reached ({email_sent}/{eff_cap}) — live emails are blocked "
                        "unless overridden in Advanced mode.")
    elif email_sent >= int(settings.email_daily_warn):
        warnings.append(f"Email usage approaching today's cap ({email_sent}/{eff_cap}).")
    wa_limit = int(tenant.daily_limit) if tenant and tenant.daily_limit else None
    if wa_limit and wa_sent >= wa_limit:
        warnings.append(f"WhatsApp daily limit reached ({wa_sent}/{wa_limit}) for this tenant.")

    intervals = await get_all_send_intervals(db)
    # Back-compat: `pacing` remains the email interval (legacy consumers)
    pacing = {"min_delay_sec": intervals["email"]["min_delay_sec"], "max_delay_sec": intervals["email"]["max_delay_sec"]}
    warnings.extend([w for w in intervals["email"].get("warnings", []) if w not in warnings])
    warnings.extend([w for w in intervals["whatsapp"].get("warnings", []) if w not in warnings])
    return {
        "day": today.isoformat(),
        "email": {
            "sender": email_sender, "sent_today": email_sent,
            "provider": active_email_provider(),
            "provider_label": PROVIDER_LABELS.get(active_email_provider(), active_email_provider().upper()),
            "daily_cap": int(settings.email_daily_cap), "effective_cap": eff_cap,
            "remaining": max(eff_cap - email_sent, 0), "warn_at": int(settings.email_daily_warn),
            "warmup": warmup,
            "min_delay_sec": intervals["email"]["min_delay_sec"],
            "max_delay_sec": intervals["email"]["max_delay_sec"],
        },
        "whatsapp": {
            "sender": wa_sender, "sent_today": wa_sent, "daily_limit": wa_limit,
            "min_delay_sec": intervals["whatsapp"]["min_delay_sec"],
            "max_delay_sec": intervals["whatsapp"]["max_delay_sec"],
        },
        "suppressions_count": supp_count,
        "pacing": pacing,
        "intervals": intervals,
        "opt_out_footer": settings.opt_out_footer,
        "warnings": warnings,
    }


async def preflight_payload(db: AsyncSession, campaign: Campaign, template: Template,
                            tenant: Tenant | None, lead_uids: list | None = None) -> Dict[str, Any]:
    """Step-4 pre-flight: eligible targets, opt-out skips, cap headroom, duration, lint."""
    from .dispatcher import is_suppressed, lead_send_count, make_idempotency_key

    pol = await policy_payload(db, tenant)
    _lq = select(Lead).where(Lead.campaign_id == campaign.id)
    if lead_uids:
        _lq = _lq.where(Lead.lead_uid.in_(list(lead_uids)))
    leads = (await db.execute(_lq.order_by(Lead.created_at.asc()).limit(200))).scalars().all()
    today_utc = datetime.now(timezone.utc).date().isoformat()
    target = skipped_opt = skipped_other = 0
    for lead in leads:
        if lead.human_lock or lead.status_color == "RED":
            skipped_other += 1
        elif await is_suppressed(db, lead.normalized_phone, lead.email):
            skipped_opt += 1
        elif await lead_send_count(db, lead.id, campaign.id) >= campaign.max_per_contact:
            skipped_other += 1
        else:
            idem = make_idempotency_key(lead.id, campaign.id, template.channel, template.id, today_utc)
            from ..models import Event as _Event
            ev = await db.execute(select(_Event.id).where(_Event.idempotency_key == idem).limit(1))
            if ev.scalar_one_or_none():
                skipped_other += 1
            else:
                target += 1

    ch = (template.channel or "EMAIL").upper()
    interval = await get_send_interval(db, "WHATSAPP" if ch == "WHATSAPP" else "EMAIL")
    duration = estimate_batch_duration_sec(target, interval["min_delay_sec"], interval["max_delay_sec"])
    exceeds = bool(ch == "EMAIL" and target > pol["email"]["remaining"])
    lint = lint_template(template.subject or "", template.body_template or "",
                         opt_out_enabled=bool(getattr(template, "opt_out_footer", True)),
                         opt_out_text=settings.opt_out_footer)
    return {
        **pol,
        "channel": ch,
        "target_count": target,
        "skipped_opt_outs": skipped_opt,
        "skipped_other": skipped_other,
        "estimated_duration_sec": duration["estimated_total_sec"],
        "estimated_batch_duration": duration,
        "active_interval": interval,
        "exceeds_daily_cap": exceeds,
        "lint": lint,
    }
