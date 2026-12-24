from __future__ import annotations
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import SessionLocal
from ..models import Lead, OutreachTouch, Suppression
from .dedup import find_value
from .parser import render_template
from .rotation import normalize_niche

DEMO_URL_KEYS = ["demo_url", "demo url", "demo link", "demo", "website", "site"]
OBSERVATION_KEYS = ["observation", "observations", "note", "notes", "remark", "remarks", "about"]
INSTAGRAM_URL_KEYS = ["instagram_url", "instagram", "ig_url", "ig profile", "ig"]
LINKEDIN_URL_KEYS = ["linkedin_url", "linkedin", "li profile", "linkedin profile", "li"]


def _now():
    return datetime.now(timezone.utc)


def lead_display_name(lead) -> str:
    cols = getattr(lead, "raw_columns_json", None) or {}
    return str(cols.get("Name") or cols.get("name") or cols.get("Company") or cols.get("company")
               or cols.get("Full Name") or "there")


def _first_name(lead) -> str:
    return lead_display_name(lead).strip().split()[0] if lead_display_name(lead).strip() else "there"


def _clean(value, limit: int = 1000) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s[:limit] if s else None


def find_outreach_fields(row: Dict[str, Any]) -> Dict[str, str | None]:
    """Map generic sheet columns (Demo_URL/Observation/Instagram_URL/LinkedIn_URL) to typed fields."""
    return {
        "demo_url": _clean(find_value(row, DEMO_URL_KEYS), 500),
        "observation": _clean(find_value(row, OBSERVATION_KEYS), 1000),
        "instagram_url": _clean(find_value(row, INSTAGRAM_URL_KEYS), 500),
        "linkedin_url": _clean(find_value(row, LINKEDIN_URL_KEYS), 500),
        "niche": normalize_niche(find_value(row, ["niche", "business type", "business_type", "category", "industry"])),
        "city": _clean(find_value(row, ["city", "location", "town"]), 80),
    }


def rules_opening_line(lead) -> str:
    first = _first_name(lead)
    obs = re.sub(r"\s+", " ", (getattr(lead, "observation", None) or "")).strip()
    if len(obs) > 90:
        obs = obs[:90].rsplit(" ", 1)[0].strip()
    obs = obs.rstrip(".")
    demo = (getattr(lead, "demo_url", None) or "").strip()
    if obs and demo:
        return f"Hi {first}, noticed {obs} — I recorded a quick demo that may help: {demo}"
    if obs:
        return f"Hi {first}, noticed {obs} — thought this could help your team."
    if demo:
        return f"Hi {first}, I put together a short demo based on what we do: {demo}"
    return f"Hi {first}, reaching out from Erster Mond — we help businesses recover missed leads with follow-up automation."


def _gemini_context(lead) -> Dict[str, Any]:
    return {
        "lead_uid": lead.lead_uid,
        "name": lead_display_name(lead)[:80],
        "observation": (getattr(lead, "observation", None) or "")[:400],
        "demo_url": (getattr(lead, "demo_url", None) or "")[:300],
    }


async def _gemini_opening_lines(contexts: List[Dict[str, Any]]) -> Dict[str, str] | None:
    key = (settings.gemini_api_key or "").strip()
    if not settings.gemini_enabled or not key or not contexts:
        return None
    model = (settings.gemini_model or "gemini-2.0-flash").strip()
    prompt = (
        "Write ONE tailored opening line (max 200 characters, single line, no greeting name needed "
        "beyond what fits naturally) for each lead, using ONLY the given observation and demo_url. "
        "Never invent facts. If observation is empty, write a generic but polite opener. "
        "Return ONLY a JSON array of {\"lead_uid\": ..., \"opening_line\": ...}.\nLeads:\n"
        + json.dumps(contexts)
    )
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key},
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json"}})
        if r.status_code >= 300:
            return None
        data = r.json() or {}
        text = ((((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])[0].get("text") or "")
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            parsed = [parsed]
        if not isinstance(parsed, list):
            return None
        out: Dict[str, str] = {}
        for item in parsed:
            if isinstance(item, dict) and item.get("lead_uid") and item.get("opening_line"):
                line = re.sub(r"\s+", " ", str(item["opening_line"])).strip()[:600]
                if line:
                    out[str(item["lead_uid"])] = line
        return out or None
    except Exception:
        return None


async def generate_opening_lines(db: AsyncSession, leads: List[Lead], force: bool = False) -> Dict[str, int]:
    targets = [l for l in leads if force or not getattr(l, "opening_line", None)
               or getattr(l, "opening_line_source", None) != "manual"]
    counts = {"gemini": 0, "rules": 0, "skipped": len(leads) - len(targets)}
    gemini: Dict[str, str] = {}
    for i in range(0, len(targets), 25):
        chunk = targets[i:i + 25]
        result = await _gemini_opening_lines([_gemini_context(l) for l in chunk])
        if result:
            gemini.update(result)
    for lead in targets:
        if lead.lead_uid in gemini:
            lead.opening_line = gemini[lead.lead_uid]
            lead.opening_line_source = "gemini"
            counts["gemini"] += 1
        else:
            lead.opening_line = rules_opening_line(lead)
            lead.opening_line_source = "rules"
            counts["rules"] += 1
        lead.opening_generated_at = _now()
    if targets:
        await db.flush()
    return counts


async def generate_openings_background(lead_ids: List[str], force: bool = False) -> None:
    if not lead_ids:
        return
    try:
        async with SessionLocal() as db:
            for i in range(0, len(lead_ids), 25):
                chunk = lead_ids[i:i + 25]
                rows = (await db.execute(select(Lead).where(Lead.id.in_(chunk)))).scalars().all()
                by_id = {l.id: l for l in rows}
                leads = [by_id[x] for x in chunk if x in by_id]
                await generate_opening_lines(db, leads, force=force)
                await db.commit()
    except Exception as e:
        print(f"[outreach] opening-line generation failed: {type(e).__name__}: {e}")


def schedule_opening_lines(lead_ids: List[str], force: bool = False) -> None:
    if not lead_ids:
        return
    import asyncio
    try:
        asyncio.create_task(generate_openings_background(list(lead_ids), force=force))
    except RuntimeError:
        pass


async def outreach_stop_reason(db: AsyncSession, lead: Lead) -> str | None:
    """Single gate: any stopped/DNC/suppressed lead must receive no further touches."""
    if getattr(lead, "outreach_stopped_at", None):
        return lead.outreach_stop_reason or "stopped"
    if getattr(lead, "tier", None) == "DO_NOT_CONTACT":
        return "DO_NOT_CONTACT"
    conds = []
    if lead.normalized_phone:
        conds.append(Suppression.normalized_phone == lead.normalized_phone)
    if lead.email:
        conds.append(Suppression.email == lead.email)
    if conds:
        q = await db.execute(select(Suppression.id).where(or_(*conds)).limit(1))
        if q.scalar_one_or_none():
            return "suppressed"
    return None


async def stop_all_touches(db: AsyncSession, lead: Lead, reason: str, *,
                           mark_dnc: bool = False, suppress: bool = False) -> None:
    """Stop every remaining touch for a lead: stamp gate, optionally DNC/suppress, cancel pending touches."""
    if not lead.outreach_stopped_at:
        lead.outreach_stopped_at = _now()
        lead.outreach_stop_reason = (reason or "stopped")[:200]
    if mark_dnc:
        lead.tier = "DO_NOT_CONTACT"
        lead.score = 0
        lead.needs_intervention = False
    if suppress:
        if lead.normalized_phone:
            exists = await db.execute(select(Suppression).where(
                Suppression.normalized_phone == lead.normalized_phone))
            if not exists.scalar_one_or_none():
                db.add(Suppression(normalized_phone=lead.normalized_phone, reason="STOP"))
        if lead.email:
            exists = await db.execute(select(Suppression).where(Suppression.email == lead.email))
            if not exists.scalar_one_or_none():
                db.add(Suppression(email=lead.email, reason="STOP"))
    touches = (await db.execute(select(OutreachTouch).where(
        OutreachTouch.lead_id == lead.id,
        OutreachTouch.status.in_(["PENDING", "QUEUED"])))).scalars().all()
    for t in touches:
        t.status = "CANCELLED"
    await db.flush()


def _render_with_template(template, lead: Lead, row: Dict[str, Any]) -> str:
    return render_template(template.body_template, row, template.fallback_map or {})


def _render_subject(template, lead: Lead, row: Dict[str, Any]) -> str:
    if not getattr(template, "subject", None):
        return ""
    return render_template(template.subject, row, template.fallback_map or {})


def build_channel_messages(lead: Lead, email_template=None, whatsapp_template=None, demo_vars: Dict[str, str] | None = None) -> Dict[str, Any]:
    """Ready-to-use per-channel messages from the lead's opening line (+ optional saved templates)."""
    first = _first_name(lead)
    name = lead_display_name(lead)
    opening = (getattr(lead, "opening_line", None) or rules_opening_line(lead)).strip()
    demo = (getattr(lead, "demo_url", None) or (demo_vars or {}).get("DEMO_URL") or "").strip()
    row: Dict[str, Any] = dict(lead.raw_columns_json or {})
    row.setdefault("Name", name)
    row.setdefault("Phone", lead.normalized_phone or lead.raw_phone or "")
    row.setdefault("Email", lead.email or "")
    row["OpeningLine"] = opening
    row["opening_line"] = opening
    row["Demo_URL"] = demo or row.get("Demo_URL") or ""
    for _k, _v in (demo_vars or {}).items():
        if _v and _k != "DEMO_URL":  # imported per-lead Demo_URL already set above and wins
            row[_k] = _v

    demo_suffix = f" Demo: {demo}" if demo and demo not in opening else ""

    if email_template is not None:
        email_body = _render_with_template(email_template, lead, row)
        email_subject = _render_subject(email_template, lead, row) or f"A quick note for {name}"
    else:
        email_subject = f"A quick note for {name}"
        email_body = (f"Hi {first},\n\n{opening}\n\n"
                      f"If useful, the 2-minute demo is the link above — happy to walk through it live.\n\n"
                      f"— Erster Mond")

    if whatsapp_template is not None:
        wa_body = _render_with_template(whatsapp_template, lead, row)
    else:
        wa_body = f"Hi {first} — {opening}{demo_suffix}"

    dm = f"Hi {first}! {opening}"[:500]
    note = f"Hi {first}, {opening} Would love to connect."[:300]
    script = [
        f"Hi {first}, this is calling from Erster Mond. {opening}",
        demo and f"The short demo is here: {demo}" or "I can send you a short demo link right after this call.",
        "Would it be okay if I share that 2-minute demo on WhatsApp so you can see it?",
    ]
    return {
        "email": {"subject": email_subject, "body": email_body},
        "whatsapp": {"body": wa_body},
        "instagram": {"dm": dm},
        "linkedin": {"note": note},
        "call": {"script": script},
    }
