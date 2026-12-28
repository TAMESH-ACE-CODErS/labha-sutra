from __future__ import annotations
import asyncio
import hashlib
import random
from datetime import datetime, timezone
from typing import Any, Dict, List
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import Lead, Event, Campaign, Template, Suppression, Tenant, SendLog
from ..config import settings
from .parser import render_template, detect_intent, normalize_phone, normalize_email, phone_validation_reason, find_unresolved_template
from ..adapters.whatsapp import send_whatsapp, check_whatsapp_exists, probe_whatsapp_gateway, waha_session_status, MOCK_DETAIL
from ..adapters.email_sender import send_email
from .sending_policy import daily_sent, effective_email_cap, increment_daily, sender_key_for
from .runtime_settings import get_send_interval
from .rotation import lead_niche, pool_for_templates, select_template
from .demo_registry import assign_demo, competitor_for_lead, demo_variables
from .qualification import score_lead_rules
from .alerts import create_alert, maybe_delivery_failure_alert
from .outreach import stop_all_touches

CHANNEL_SENDERS = {
    "WHATSAPP": send_whatsapp,
    "EMAIL": send_email,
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
    override_daily_cap: bool = False,
    commit_each_send: bool = False,
    pool_templates: list | None = None,
    rotation_mode: str = "single",
    assignments: Dict[str, Dict[str, Any]] | None = None,
    rng=None,
    progress: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    results = {
        "attempted": 0, "sent": 0, "mock_sent": 0, "dry_run": 0, "skipped": 0, "failed": 0,
        "invalid_phone_count": 0, "not_on_whatsapp_count": 0,
        "skipped_opt_out": 0, "blocked_daily_cap": 0, "skipped_stopped": 0,
        "details": [],
    }
    sender = CHANNEL_SENDERS.get(template.channel)
    is_draft_channel = template.channel in DRAFT_ONLY_CHANNELS
    if not sender and not is_draft_channel:
        raise ValueError(f"Unsupported channel: {template.channel}")

    wa_gw = await probe_whatsapp_gateway()
    wa_session = getattr(tenant, "waha_session", None) or settings.waha_session
    if template.channel == "WHATSAPP" and getattr(tenant, "waha_session", None):
        # Cloud mode: probe the tenant's own session, not the global default
        sess = await waha_session_status(wa_session)
        live = bool(sess.get("ok") and str(sess.get("status") or "").upper() in {"WORKING", "CONNECTED"})
        wa_gw = {**wa_gw, "mode": "LIVE" if live else "MOCK",
                 "detail": sess.get("detail") or wa_gw["detail"]}
    results["gateway_mode"] = wa_gw["mode"] if template.channel == "WHATSAPP" else "N/A"
    results["gateway_detail"] = wa_gw["detail"] if template.channel == "WHATSAPP" else ""

    # Safe-sending policy: email daily cap (per sender) + warm-up effective cap
    email_eff_cap = None
    email_sent_today = 0
    if template.channel == "EMAIL" and not dry_run:
        email_eff_cap, _warm = await effective_email_cap(db, tenant)
        email_sent_today = await daily_sent(db, "EMAIL", sender_key_for("EMAIL", tenant))
        results["email_daily_cap"] = email_eff_cap
        results["email_sent_today_start"] = email_sent_today

    # Randomized X-Y pacing (live sends only; never fixed, never burst)
    _interval = await get_send_interval(db, "WHATSAPP" if template.channel == "WHATSAPP" else "EMAIL")
    _min_delay = int(_interval["min_delay_sec"])
    _max_delay = int(_interval["max_delay_sec"])
    results["send_interval"] = {"channel": ("WHATSAPP" if template.channel == "WHATSAPP" else "EMAIL"),
                                "min_delay_sec": _min_delay, "max_delay_sec": _max_delay,
                                "source": _interval.get("source")}
    _prev_live_sent = False

    now_utc = _now()
    ist_minutes = (now_utc.hour * 60 + now_utc.minute + 330) % (24 * 60)
    ist_h, ist_m = divmod(ist_minutes, 60)
    quiet = is_quiet_hours(ist_h, ist_m, tenant.quiet_hours_start, tenant.quiet_hours_end)
    if quiet and not dry_run and not force:
        return {**results, "skipped": len(leads), "blocked": "quiet_hours",
                "local_time_ist": f"{ist_h:02d}:{ist_m:02d}"}

    today = now_utc.date().isoformat()
    _pool_by_id = {t.id: t for t in (pool_templates or [template])}
    _batch_seq: Dict[str, int] = {}
    _comp_cache: Dict[tuple, Any] = {}
    for lead_idx, lead in enumerate(leads):
        reason = None
        suppressed = await is_suppressed(db, lead.normalized_phone, lead.email)
        if getattr(lead, "outreach_stopped_at", None) or getattr(lead, "tier", None) == "DO_NOT_CONTACT":
            reason = "outreach_stopped"
        elif suppressed:
            reason = "suppressed"
        elif lead.human_lock:
            reason = "human_lock"
        elif lead.status_color == "RED":
            reason = "status_red"
        else:
            count = await lead_send_count(db, lead.id, campaign.id)
            if count >= campaign.max_per_contact:
                reason = "max_per_contact_reached"

        if reason:
            results["skipped"] += 1
            if reason == "suppressed":
                results["skipped_opt_out"] += 1
                snapshot = {"to_phone": lead.normalized_phone or lead.raw_phone, "to_email": lead.email,
                            "template_id": template.id, "template_name": template.name}
                _log_event(db, lead, "SKIPPED_OPT_OUT", template.channel, None, snapshot,
                           {"status": "skipped_opt_out", "provider": "none", "delivered": False},
                           "SKIPPED_OPT_OUT: recipient is on the opt-out/DND suppression list")
                if commit_each_send:
                    await db.commit()
                results["details"].append({"lead_uid": lead.lead_uid, "status": "SKIPPED_OPT_OUT",
                                           "reason": reason,
                                           "error_reason": "SKIPPED_OPT_OUT: recipient opted out"})
            elif reason == "outreach_stopped":
                results["skipped_stopped"] += 1
                snapshot = {"to_phone": lead.normalized_phone or lead.raw_phone, "to_email": lead.email,
                            "template_id": template.id, "template_name": template.name}
                _log_event(db, lead, "SKIPPED_STOPPED", template.channel, None, snapshot,
                           {"status": "skipped_stopped", "provider": "none", "delivered": False},
                           f"SKIPPED_STOPPED: outreach stopped ({lead.outreach_stop_reason or 'DO_NOT_CONTACT'})")
                if commit_each_send:
                    await db.commit()
                results["details"].append({"lead_uid": lead.lead_uid, "status": "SKIPPED_STOPPED",
                                           "reason": reason,
                                           "error_reason": "SKIPPED_STOPPED: lead replied or was marked STOP/DO_NOT_CONTACT"})
            else:
                results["details"].append({"lead_uid": lead.lead_uid, "status": "skipped", "reason": reason,
                                           "error_reason": reason.upper()})
            continue

        # --- Rotation: choose this lead's template (preview assignments win) ---
        send_channel = template.channel
        chosen = template
        demo_vars: Dict[str, str] = {}
        _from_assignment = False
        if assignments and lead.lead_uid in assignments:
            _a = assignments[lead.lead_uid] or {}
            chosen = _pool_by_id.get(_a.get("template_id")) or template
            demo_vars = {
                "DEMO_NAME": str(_a.get("demo_name") or ""), "DEMO_URL": str(_a.get("demo_url") or ""),
                "DEMO_HIGHLIGHT": str(_a.get("demo_highlight") or ""),
                "COMPETITOR_NAME": str(_a.get("competitor_name") or ""),
                "COMPETITOR_EDGE": str(_a.get("competitor_edge") or ""),
                "COMPETITOR_SUMMARY": str(_a.get("competitor_summary") or ""),
            }
            _from_assignment = True
        elif pool_templates is not None and (rotation_mode or "single") != "single":
            _pool = pool_for_templates(pool_templates, send_channel, lead_niche(lead))
            _seq_needed = 1
            if rotation_mode == "sequence":
                _prior = int((await db.execute(select(func.count(SendLog.id)).where(
                    SendLog.lead_id == lead.id, SendLog.campaign_id == campaign.id,
                    SendLog.dry_run.is_(False), SendLog.status == "SENT"))).scalar() or 0)
                _seq_needed = _prior + _batch_seq.get(lead.id, 0) + 1
            chosen, _rot_warn = select_template(_pool, rotation_mode, anchor=template, rng=rng,
                                                sequence_step_needed=_seq_needed)
            if chosen is None:
                results["failed"] += 1
                results["details"].append({"lead_uid": lead.lead_uid, "status": "FAILED",
                                           "error_reason": _rot_warn or "NO_TEMPLATE_FOR_NICHE"})
                if _rot_warn:
                    results.setdefault("rotation_warnings", []).append(_rot_warn)
                continue
            if _rot_warn:
                results.setdefault("rotation_warnings", []).append(_rot_warn)

        idem = make_idempotency_key(lead.id, campaign.id, send_channel, chosen.id, today)
        existing = await db.execute(select(Event).where(Event.idempotency_key == idem).limit(1))
        if existing.scalar_one_or_none():
            results["skipped"] += 1
            results["details"].append({"lead_uid": lead.lead_uid, "status": "skipped",
                                       "reason": "duplicate_idempotency", "error_reason": "DUPLICATE_IDEMPOTENCY"})
            continue

        # Demo + competitor assignment (alternating per niche; dry runs peek without advancing)
        if not _from_assignment:
            _demo, _used_niche = await assign_demo(db, lead_niche(lead), advance=not dry_run)
            _ckey = (lead_niche(lead), str(getattr(lead, "city", None) or ""))
            if _ckey not in _comp_cache:
                _comp_cache[_ckey] = await competitor_for_lead(db, lead)
            demo_vars = demo_variables(_demo, _comp_cache[_ckey])
        chosen_demo_url = getattr(lead, "demo_url", None) or demo_vars.get("DEMO_URL") or ""  # imported per-lead demo wins; registry alternates otherwise

        ownership = (campaign.column_ownership_json or {}) if hasattr(campaign, 'column_ownership_json') else {}
        safe_row = dict(lead.raw_columns_json or {})
        safe_row["OpeningLine"] = getattr(lead, "opening_line", None) or ""
        safe_row["opening_line"] = safe_row["OpeningLine"]
        for _k, _v in (("Demo_URL", getattr(lead, "demo_url", None)), ("Observation", getattr(lead, "observation", None)),
                       ("Instagram_URL", getattr(lead, "instagram_url", None)), ("LinkedIn_URL", getattr(lead, "linkedin_url", None))):
            if _v:
                safe_row.setdefault(_k, _v)
        for _k, _v in demo_vars.items():
            if _v:
                safe_row[_k] = _v
        safe_row["NICHE"] = lead_niche(lead)
        if chosen_demo_url:
            safe_row["Demo_URL"] = chosen_demo_url
            safe_row["DEMO_URL"] = chosen_demo_url
        body = render_template(chosen.body_template, safe_row, chosen.fallback_map or {})
        subject = render_template(chosen.subject or "", safe_row, chosen.fallback_map or {}) if chosen.subject else None
        # Optional opt-out footer (applies to plain text and HTML email body)
        if getattr(chosen, "opt_out_footer", True) and send_channel in {"EMAIL", "WHATSAPP"}:
            _footer = (settings.opt_out_footer or "").strip()
            if _footer and _footer.lower() not in body.lower():
                body = body.rstrip() + "\n\n" + _footer
        # Email HTML: render html_body with escaped values, sanitize, append signature if include_signature
        html_body = None
        if getattr(chosen, "html_body", None) and send_channel in {"EMAIL"}:
            from .html_sanitize import sanitize_html
            from .parser import render_template_html
            from .erster_mond_signature import erster_mond_signature_html
            html_body = render_template_html(chosen.html_body, safe_row, chosen.fallback_map or {})
            html_body = sanitize_html(html_body)
            if getattr(chosen, "include_signature", True):
                sig = sanitize_html(erster_mond_signature_html(include_signature=True))
                if sig and sig not in html_body:
                    html_body = html_body.rstrip() + "\n" + sig
            if getattr(chosen, "opt_out_footer", True):
                _hfooter = (settings.opt_out_footer or "").strip()
                if _hfooter and _hfooter.lower() not in html_body.lower():
                    from html import escape as _html_escape
                    html_body = html_body.rstrip() + "<br><br><em>" + _html_escape(_hfooter) + "</em>"
        # Hard-block: unresolved [Token] placeholders on live sends
        from .html_sanitize import find_unresolved_placeholders
        unresolved = find_unresolved_template(chosen.body_template, safe_row, chosen.fallback_map or {})
        unresolved += find_unresolved_template(getattr(chosen, "html_body", None), safe_row, chosen.fallback_map or {})
        unresolved += find_unresolved_placeholders(body)
        if html_body:
            unresolved += find_unresolved_placeholders(html_body)
        if unresolved and not dry_run:
            err = "Unresolved placeholder(s): " + ", ".join(sorted(set(unresolved)))
            results["skipped"] += 1
            try:
                _log_event(db, lead, "SKIPPED", send_channel, idem,
                           {"template_id": chosen.id, "template_name": chosen.name,
                            "to_email": lead.email},
                           {"status": "skipped", "provider": "none", "delivered": False}, err)
            except Exception:
                pass
            continue

        payload = {
            "to_phone": lead.normalized_phone or lead.raw_phone,
            "to_email": lead.email,
            "subject": subject,
            "body": body,
            "media_url": chosen.media_url,
            "attachments": [dict(a) for a in (getattr(chosen, "attachments_json", None) or []) if isinstance(a, dict)],
            "wa_session": wa_session,
            "from_name": getattr(tenant, "email_from_name", "") or settings.gmail_from_name,
            "reply_to": getattr(tenant, "reply_to_email", None),
            "cta_links": chosen.cta_links or [],
            "demo_url": chosen_demo_url,
            "demo_name": demo_vars.get("DEMO_NAME") or None,
            "competitor_name": demo_vars.get("COMPETITOR_NAME") or None,
            # Snapshot: send history stays readable even if the template is later deleted forever
            "template_id": chosen.id,
            "template_name": chosen.name,
            # Email HTML template support
            "html_body": html_body,
            "inline_images": getattr(chosen, "inline_images_json", None) or [],
            "opt_out_footer_enabled": bool(getattr(chosen, "opt_out_footer", True)),
        }


        results["attempted"] += 1
        try:
            # Strict phone validation BEFORE any send or dry-run completion
            if send_channel == "WHATSAPP":
                valid_phone = normalize_phone(lead.normalized_phone or lead.raw_phone)
                if not valid_phone:
                    err = phone_validation_reason(lead.normalized_phone or lead.raw_phone) or "INVALID_PHONE"
                    results["invalid_phone_count"] += 1
                    send_result = {"status": "invalid_phone", "provider": "none", "delivered": False}
                    _log_event(db, lead, "INVALID_PHONE", send_channel, idem, payload, send_result, err)
                    db.add(SendLog(lead_id=lead.id, campaign_id=campaign.id, tenant_id=tenant.id,
                                   template_id=chosen.id, template_name=chosen.name, channel=send_channel,
                                   demo_name=demo_vars.get("DEMO_NAME") or None, demo_url=chosen_demo_url,
                                   competitor_name=demo_vars.get("COMPETITOR_NAME") or None,
                                   rotation_mode=rotation_mode, dry_run=bool(dry_run), status="INVALID_PHONE",
                                   error_reason=(err or "")[:500]))
                    results["details"].append({"lead_uid": lead.lead_uid, "status": "INVALID_PHONE",
                                               "error_reason": err})
                    continue
                payload["to_phone"] = valid_phone
            elif send_channel == "EMAIL" and not normalize_email(lead.email):
                err = "FAILED: INVALID_EMAIL — valid email required"
                results["failed"] += 1
                send_result = {"status": "failed", "provider": "none", "delivered": False}
                _log_event(db, lead, "FAILED", send_channel, idem, payload, send_result, err)
                results["details"].append({"lead_uid": lead.lead_uid, "status": "FAILED", "error_reason": err})
                continue

            if (send_channel == "EMAIL" and not dry_run and not override_daily_cap
                    and email_eff_cap is not None and email_sent_today >= email_eff_cap):
                results["blocked_daily_cap"] += 1
                err = (f"BLOCKED_DAILY_CAP: email daily cap {email_eff_cap} reached "
                       f"(sent today: {email_sent_today}) — override in Advanced mode to send anyway")
                results["details"].append({"lead_uid": lead.lead_uid, "status": "BLOCKED_DAILY_CAP",
                                           "error_reason": err})
                continue

            sent_live = False
            delay_applied_sec = 0
            if send_channel in DRAFT_ONLY_CHANNELS:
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
                # Randomized X-Y pacing between consecutive LIVE sends (never fixed, never burst).
                if _prev_live_sent and send_channel in {"EMAIL", "WHATSAPP"}:
                    delay_applied_sec = int(rng.randint(_min_delay, _max_delay)) if rng else int(random.randint(_min_delay, _max_delay))
                    if progress is not None:
                        progress.update({
                            "waiting": True,
                            "next_delay_sec": delay_applied_sec,
                            "next_send_at": (_now().timestamp() + delay_applied_sec),
                            "send_interval": {"channel": send_channel, "min_delay_sec": _min_delay, "max_delay_sec": _max_delay},
                        })
                    await asyncio.sleep(delay_applied_sec)
                    if progress is not None:
                        progress.update({"waiting": False, "next_delay_sec": None, "next_send_at": None})
                # Live send: optional WhatsApp registration check on live gateways
                if (send_channel == "WHATSAPP" and check_whatsapp and settings.whatsapp_check_exists
                        and wa_gw["mode"] == "LIVE"):
                    exists_res = await check_whatsapp_exists(payload["to_phone"], wa_session)
                    if exists_res.get("checked") and exists_res.get("exists") is False:
                        err = "NOT_ON_WHATSAPP: " + (exists_res.get("detail") or "Number is not registered on WhatsApp")
                        results["not_on_whatsapp_count"] += 1
                        send_result = {"status": "not_on_whatsapp", "provider": wa_gw["provider"],
                                       "delivered": False, "check": exists_res}
                        _log_event(db, lead, "NOT_ON_WHATSAPP", send_channel, idem, payload, send_result, err)
                        db.add(SendLog(lead_id=lead.id, campaign_id=campaign.id, tenant_id=tenant.id,
                                       template_id=chosen.id, template_name=chosen.name, channel=send_channel,
                                       demo_name=demo_vars.get("DEMO_NAME") or None, demo_url=chosen_demo_url,
                                       competitor_name=demo_vars.get("COMPETITOR_NAME") or None,
                                       rotation_mode=rotation_mode, dry_run=bool(dry_run), status="NOT_ON_WHATSAPP",
                                       delay_applied_sec=delay_applied_sec,
                                       error_reason=(err or "")[:500]))
                        results["details"].append({"lead_uid": lead.lead_uid, "status": "NOT_ON_WHATSAPP",
                                                   "error_reason": err, "delay_applied_sec": delay_applied_sec})
                        # gap was consumed; do not mark as live-sent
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
                if event_type == "SENT":
                    sent_live = True
                    await increment_daily(db, send_channel, sender_key_for(send_channel, tenant), tenant.id)
                    if send_channel == "EMAIL":
                        email_sent_today += 1
                    if progress is not None:
                        progress["sent_live"] = int(progress.get("sent_live") or 0) + 1
                        progress["last_sent_at"] = _now().isoformat()

            _log_event(db, lead, event_type, send_channel, idem, payload, send_result, error_reason)
            db.add(SendLog(lead_id=lead.id, campaign_id=campaign.id, tenant_id=tenant.id,
                           template_id=chosen.id, template_name=chosen.name, channel=send_channel,
                           demo_name=demo_vars.get("DEMO_NAME") or None, demo_url=chosen_demo_url,
                           competitor_name=demo_vars.get("COMPETITOR_NAME") or None,
                           rotation_mode=rotation_mode, dry_run=bool(dry_run), status=event_type,
                           delay_applied_sec=(int(delay_applied_sec) if (delay_applied_sec or sent_live) else None),
                           error_reason=(error_reason or "")[:500] or None))
            _batch_seq[lead.id] = _batch_seq.get(lead.id, 0) + 1
            results["details"].append({
                "lead_uid": lead.lead_uid, "status": event_type, "channel": send_channel,
                "template_id": chosen.id, "template_name": chosen.name, "demo_url": chosen_demo_url,
                "delay_applied_sec": int(delay_applied_sec),
                "error_reason": error_reason,
            })
            if send_channel == "EMAIL" and event_type == "FAILED":
                _blob = (str(error_reason or "") + " " + str(send_result.get("error") or "")).lower()
                if any(k in _blob for k in ("quota", "rate limit", "rate_limit", "too many", "535", "daily limit", "exceeded")):
                    await create_alert(
                        db, alert_type="GMAIL_RATE_LIMIT", dedupe_key=f"gmail_limit:{today}",
                        title="Gmail/provider rate limit suspected",
                        detail=f"Send failed with: {str(error_reason)[:200]}. Check provider quota before continuing.",
                        severity="high", campaign_id=campaign.id)
            if event_type == "FAILED" and send_channel in {"WHATSAPP", "EMAIL"}:
                await maybe_delivery_failure_alert(db, lead)
            if sent_live:
                _prev_live_sent = True
                if commit_each_send:
                    await db.commit()
        except Exception as e:
            results["failed"] += 1
            err = f"FAILED: {type(e).__name__}: {e}"
            _log_event(db, lead, "FAILED", send_channel, idem, payload,
                       {"status": "failed", "provider": "none", "delivered": False}, err)
            results["details"].append({"lead_uid": lead.lead_uid, "status": "FAILED", "error_reason": err})

    await db.commit()
    parts = []
    if results.get('sent'): parts.append(f"{results['sent']} sent")
    if results.get('mock_sent'): parts.append(f"{results['mock_sent']} mock-sent")
    if results.get('dry_run'): parts.append(f"{results['dry_run']} dry-run")
    skipped_invalid = int(results.get('invalid_phone_count') or 0) + int(results.get('skipped_opt_out') or 0) + int(results.get('skipped_stopped') or 0)
    other_skipped = int(results.get('skipped') or 0) - int(results.get('skipped_opt_out') or 0) - int(results.get('skipped_stopped') or 0)
    if results.get('invalid_phone_count'): parts.append(f"{results['invalid_phone_count']} skipped (invalid number)")
    if results.get('not_on_whatsapp_count'): parts.append(f"{results['not_on_whatsapp_count']} skipped (not on WhatsApp)")
    if other_skipped > 0: parts.append(f"{other_skipped} skipped")
    if results.get('failed'): parts.append(f"{results['failed']} failed (view details)")
    results['summary_text'] = "Completed: " + (", ".join(parts) if parts else "no recipients processed") + "."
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

    # Qualification: rules now (Gemini rescore is scheduled by the webhook/import hooks)
    q = await score_lead_rules(db, lead, reply_text=message)
    if intent == "opt_out":
        q = {**q, "tier": "DO_NOT_CONTACT", "score": 0, "needs_intervention": False,
             "suggested_next_action": "Do not contact (opted out)"}
    lead.tier = q["tier"]; lead.score = q["score"]; lead.score_reason = q["reason"]
    lead.suggested_next_action = q["suggested_next_action"]
    lead.needs_intervention = bool(q["needs_intervention"]) and intent != "opt_out"
    lead.scored_at = _now(); lead.score_source = q["source"]

    # Any reply stops every remaining automated/manual outreach touch for this lead
    await stop_all_touches(db, lead, f"reply:{intent}", mark_dnc=(intent == "opt_out"))

    ev = Event(lead_id=lead.id, event_type="REPLIED", channel=channel,
               payload_json={"message": message, "intent": intent, "tier": lead.tier,
                             "score": lead.score, "needs_intervention": lead.needs_intervention})
    db.add(ev)
    lead.status_color = color
    lead.human_lock = human_lock
    lead.last_event_at = _now()
    await db.commit()

    alert_created = False
    if lead.needs_intervention:
        _cols = lead.raw_columns_json or {}
        _name = _cols.get("Name") or _cols.get("name") or _cols.get("Company") or lead.lead_uid
        _alert, alert_created = await create_alert(
            db, alert_type="REPLY_POSITIVE", dedupe_key=f"reply:{ev.id}",
            title=f"Lead replied ({intent}): {_name}",
            detail=f"“{str(message)[:160]}” — {lead.suggested_next_action or 'Follow up personally.'}",
            lead_id=lead.id, campaign_id=lead.campaign_id,
            owner=lead.owner if getattr(lead, "owner", None) not in (None, "Unassigned") else None)
        await db.commit()
    return {"lead_uid": lead.lead_uid, "intent": intent, "status_color": color, "human_lock": human_lock,
            "tier": lead.tier, "score": lead.score, "needs_intervention": lead.needs_intervention,
            "alert_created": alert_created}
