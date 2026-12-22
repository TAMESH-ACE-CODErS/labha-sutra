from __future__ import annotations
from typing import Dict, Any, List
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import Lead, Event, Campaign, Tenant


async def compute_leakage(db: AsyncSession, campaign_id: str) -> Dict[str, Any]:
    camp = (await db.execute(select(Campaign).where(Campaign.id == campaign_id))).scalar_one_or_none()
    if not camp:
        raise ValueError("Campaign not found")
    tenant = (await db.execute(select(Tenant).where(Tenant.id == camp.tenant_id))).scalar_one()

    leads = (await db.execute(select(Lead).where(Lead.campaign_id == campaign_id))).scalars().all()
    lead_ids = [l.id for l in leads]

    # gather event counts per lead
    events_by_lead: Dict[str, List[Event]] = {lid: [] for lid in lead_ids}
    if lead_ids:
        evs = (await db.execute(select(Event).where(Event.lead_id.in_(lead_ids)))).scalars().all()
        for e in evs:
            events_by_lead.setdefault(e.lead_id, []).append(e)

    total = len(leads)
    contacted = 0
    uncontacted = 0
    replied = 0
    opted_out = 0
    inactive_no_reply = 0
    hot = 0
    warm = 0
    rejected = 0
    human_lock = 0
    failed_count = 0
    invalid_phone_count = 0
    not_on_whatsapp_count = 0
    leakage_value = 0.0

    for l in leads:
        evs = events_by_lead.get(l.id, [])
        types = {e.event_type for e in evs}
        # A dry-run, mock send, or failed attempt is NEVER a real contact.
        sent_like = bool(types & {"SENT", "DELIVERED"})
        if "FAILED" in types:
            failed_count += 1
        if "INVALID_PHONE" in types:
            invalid_phone_count += 1
        if "NOT_ON_WHATSAPP" in types:
            not_on_whatsapp_count += 1
        has_reply = "REPLIED" in types or l.status_color in {"YELLOW", "GREEN"}
        if sent_like:
            contacted += 1
        else:
            uncontacted += 1
        if "REPLIED" in types:
            replied += 1
        if "OPT_OUT" in types or l.status_color == "RED":
            opted_out += 1
            rejected += 1
        if l.status_color == "GREEN":
            hot += 1
        if l.status_color == "YELLOW":
            warm += 1
        if l.human_lock:
            human_lock += 1
        # inactive: contacted but no reply
        if sent_like and not has_reply and l.status_color not in {"RED"}:
            inactive_no_reply += 1

        # leakage value: uncontacted or inactive or yellow (needs follow-up) and not won
        deal_value = l.deal_value_override if l.deal_value_override is not None else tenant.deal_value_default
        if (not sent_like) or (sent_like and not has_reply and l.status_color != "RED"):
            leakage_value += float(deal_value or 0)

    recovered = 0  # placeholder: leads moved to GREEN after being inactive previously; needs richer event logic
    conversion_rate = round((hot / total) * 100, 2) if total else 0.0

    report = {
        "campaign": {"id": camp.id, "name": camp.name, "status": camp.status},
        "tenant": {"id": tenant.id, "name": tenant.name, "deal_value_default_inr": tenant.deal_value_default},
        "lead_performance": {
            "total_leads": total,
            "contacted": contacted,
            "uncontacted": uncontacted,
            "replied": replied,
            "hot_green": hot,
            "warm_yellow": warm,
            "rejected_red": rejected,
            "human_lock": human_lock,
            "inactive_no_reply": inactive_no_reply,
            "conversion_rate_pct": conversion_rate,
        },
        "lead_leakage": {
            "uncontacted_leads": uncontacted,
            "inactive_no_reply_leads": inactive_no_reply,
            "failed_count": failed_count,
            "invalid_phone_count": invalid_phone_count,
            "not_on_whatsapp_count": not_on_whatsapp_count,
            "unreached_failed_send_leaks": failed_count + invalid_phone_count + not_on_whatsapp_count,
            "validation_leaks": {
                "invalid_phone_count": invalid_phone_count,
                "not_on_whatsapp_count": not_on_whatsapp_count,
            },
            "estimated_leakage_value_inr": round(leakage_value, 2),
            "formula": "sum(deal_value_default_or_override for uncontacted OR contacted-but-no-reply/non-red leads)",
        },
        "recommendations": _recommendations(total, uncontacted, inactive_no_reply, hot, replied),
    }
    return report


def _recommendations(total, uncontacted, inactive, hot, replied) -> List[str]:
    recs = []
    if uncontacted > 0:
        recs.append(f"Contact {uncontacted} uncontacted leads first — this is direct revenue leakage.")
    if inactive > 0:
        recs.append(f"Run a recovery nudge to {inactive} contacted-but-silent leads with a new angle/offer.")
    if total > 0 and hot == 0:
        recs.append("No hot leads yet. Tighten the CTA and add a calendar booking link.")
    if replied == 0 and total > 0:
        recs.append("No replies recorded. Check message deliverability, sender identity, and CTA clarity.")
    if not recs:
        recs.append("Pipeline looks active. Focus on converting GREEN leads quickly with human follow-up.")
    return recs


def leakage_markdown(report: Dict[str, Any]) -> str:
    c = report["campaign"]
    lp = report["lead_performance"]
    ll = report["lead_leakage"]
    lines = [
        f"# Labha Sutra — AI Diagnostic Export",
        f"Campaign: **{c['name']}** ({c['id']})  ",
        f"Status: {c['status']}",
        "",
        "## Lead Performance",
        f"- Total leads: {lp['total_leads']}",
        f"- Contacted: {lp['contacted']}",
        f"- Uncontacted: {lp['uncontacted']}",
        f"- Replied: {lp['replied']}",
        f"- Hot (GREEN): {lp['hot_green']}",
        f"- Warm (YELLOW): {lp['warm_yellow']}",
        f"- Rejected (RED): {lp['rejected_red']}",
        f"- Human lock: {lp['human_lock']}",
        f"- Inactive (contacted, no reply): {lp['inactive_no_reply']}",
        f"- Conversion rate: {lp['conversion_rate_pct']}%",
        "",
        "## Lead Leakage",
        f"- Uncontacted leads: {ll['uncontacted_leads']}",
        f"- Inactive no-reply leads: {ll['inactive_no_reply_leads']}",
        f"- Unreached / failed send leaks: {ll['unreached_failed_send_leaks']}",
        f"- Failed sends: {ll['failed_count']} | Invalid phone: {ll['invalid_phone_count']} | Not on WhatsApp: {ll['not_on_whatsapp_count']}",
        f"- Estimated leakage value: INR {ll['estimated_leakage_value_inr']:,.2f}",
        f"- Formula: {ll['formula']}",
        "",
        "## Recommendations",
    ]
    for r in report.get("recommendations", []):
        lines.append(f"- {r}")
    lines += [
        "",
        "## Ask an AI",
        "Paste this report into ChatGPT/Gemini/Claude and ask: 'Where did we lose money this week and what 3 actions should we take first?'",
    ]
    return "\n".join(lines)
