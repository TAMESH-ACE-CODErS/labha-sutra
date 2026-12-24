from __future__ import annotations
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import SessionLocal
from ..models import Event, Lead, Suppression
from .parser import detect_intent

TIERS = ("HOT", "WARM", "COLD", "DO_NOT_CONTACT")
INTERVENTION_INTENTS = {"pricing_interest", "demo_requested", "high_priority", "positive", "info_requested"}


def _now():
    return datetime.now(timezone.utc)


def _lead_name(lead: Lead) -> str:
    cols = lead.raw_columns_json or {}
    return str(cols.get("Name") or cols.get("name") or cols.get("Company") or cols.get("company") or lead.lead_uid)


async def _is_suppressed(db: AsyncSession, lead: Lead) -> bool:
    conds = []
    if lead.normalized_phone:
        conds.append(Suppression.normalized_phone == lead.normalized_phone)
    if lead.email:
        conds.append(Suppression.email == lead.email)
    if not conds:
        return False
    from sqlalchemy import or_
    q = await db.execute(select(Suppression.id).where(or_(*conds)).limit(1))
    return q.scalar_one_or_none() is not None


async def score_lead_rules(db: AsyncSession, lead: Lead, reply_text: str | None = None) -> Dict[str, Any]:
    """Deterministic fallback scorer — used when Gemini is off/unavailable/rate-limited."""
    cols = lead.raw_columns_json or {}
    objective = str(cols.get("Objective") or cols.get("objective") or "")
    intent = detect_intent(reply_text) if reply_text else detect_intent(objective)
    if await _is_suppressed(db, lead):
        return {"tier": "DO_NOT_CONTACT", "score": 0, "source": "rules",
                "reason": "On opt-out/DND suppression list",
                "suggested_next_action": "Do not contact", "needs_intervention": False}
    if intent == "opt_out":
        return {"tier": "DO_NOT_CONTACT", "score": 0, "source": "rules",
                "reason": "Opted out (STOP/opt-out reply or objective)",
                "suggested_next_action": "Do not contact", "needs_intervention": False}

    counts = {}
    rows = (await db.execute(select(Event.event_type, func.count(Event.id)).where(
        Event.lead_id == lead.id).group_by(Event.event_type))).all()
    for etype, cnt in rows:
        counts[etype] = int(cnt or 0)

    score = 10
    signals = ["valid phone"]
    if lead.email:
        score += 5; signals.append("email on file")
    intent_points = {"pricing_interest": 25, "demo_requested": 25, "high_priority": 20,
                     "positive": 10, "info_requested": 10, "future_followup": 5}
    if intent in intent_points:
        score += intent_points[intent]; signals.append(f"intent:{intent}")
    if counts.get("REPLIED", 0) >= 1:
        score += 20; signals.append("replied")
    if counts.get("CLICKED", 0) >= 1:
        score += 10; signals.append("clicked")
    if counts.get("FAILED", 0) >= 2:
        score -= 15; signals.append("repeated send failures")
    if lead.status_color == "GREEN":
        score += 10; signals.append("marked green")
    score = max(0, min(100, score))

    if score >= 70:
        tier = "HOT"
    elif score >= 40:
        tier = "WARM"
    else:
        tier = "COLD"
    needs = bool(intent in INTERVENTION_INTENTS or score >= 85)
    if tier == "HOT":
        action = "Call within 2 hrs"
    elif intent in ("pricing_interest", "demo_requested"):
        action = "Send demo/pricing details today"
    elif tier == "WARM":
        action = "Follow up in 2-3 days"
    else:
        action = "Wait 3 days, then one gentle follow-up"
    return {"tier": tier, "score": score, "source": "rules",
            "reason": f"{tier} ({score}/100): " + ", ".join(signals[:4]),
            "suggested_next_action": action, "needs_intervention": needs}


def _gemini_context(lead: Lead, extra_text: str | None = None) -> Dict[str, Any]:
    cols = lead.raw_columns_json or {}
    domain = ""
    if lead.email and "@" in lead.email:
        domain = lead.email.split("@", 1)[1][:60]
    return {
        "lead_uid": lead.lead_uid,
        "name": _lead_name(lead)[:80],
        "objective": str(cols.get("Objective") or cols.get("objective") or "")[:300],
        "reply": (extra_text or "")[:500],
        "has_valid_phone": bool(lead.normalized_phone),
        "email_domain": domain,
        "status_color": lead.status_color or "NONE",
    }


async def _score_with_gemini(contexts: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]] | None:
    """One batched Gemini Flash call. Returns {lead_uid: result} or None on any failure."""
    key = (settings.gemini_api_key or "").strip()
    if not settings.gemini_enabled or not key or not contexts:
        return None
    model = (settings.gemini_model or "gemini-2.0-flash").strip()
    prompt = (
        "You qualify sales leads for an Indian agency (Erster Mond). "
        "For EACH lead return one object: lead_uid, tier (HOT|WARM|COLD|DO_NOT_CONTACT), "
        "score (integer 0-100), reason (one short line), suggested_next_action (short), "
        "needs_human_intervention (true only if a human should personally follow up now, "
        "e.g. asked for price/demo/call or replied positively). "
        "DO_NOT_CONTACT means opted out / STOP / hostile. "
        "Reply with ONLY a JSON array.\nLeads:\n" + json.dumps(contexts)
    )
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key},
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}})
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
        out: Dict[str, Dict[str, Any]] = {}
        for item in parsed:
            if not isinstance(item, dict) or not item.get("lead_uid"):
                continue
            tier = str(item.get("tier") or "").upper()
            if tier not in TIERS:
                continue
            try:
                score = max(0, min(100, int(item.get("score", 0))))
            except (TypeError, ValueError):
                continue
            out[str(item["lead_uid"])] = {
                "tier": tier, "score": score, "source": "gemini",
                "reason": str(item.get("reason") or "")[:300],
                "suggested_next_action": str(item.get("suggested_next_action") or "")[:200],
                "needs_intervention": bool(item.get("needs_human_intervention")),
            }
        return out or None
    except Exception:
        return None


async def qualify_leads(db: AsyncSession, leads: List[Lead],
                        contexts: Dict[str, str] | None = None) -> Dict[str, int]:
    """Score leads with Gemini (batched) and fall back per-lead to rules. Applies fields in place."""
    contexts = contexts or {}
    payloads = [_gemini_context(l, contexts.get(l.lead_uid)) for l in leads]
    gemini: Dict[str, Dict[str, Any]] = {}
    for i in range(0, len(payloads), 25):
        chunk = payloads[i:i + 25]
        result = await _score_with_gemini(chunk)
        if result:
            gemini.update(result)
    counts = {"gemini": 0, "rules": 0, "total": 0}
    for lead in leads:
        q = gemini.get(lead.lead_uid) or await score_lead_rules(db, lead, reply_text=contexts.get(lead.lead_uid))
        lead.tier = q["tier"]; lead.score = q["score"]; lead.score_reason = q["reason"]
        lead.suggested_next_action = q["suggested_next_action"]
        lead.needs_intervention = bool(q["needs_intervention"])
        if q["tier"] == "DO_NOT_CONTACT":
            lead.needs_intervention = False
        lead.scored_at = _now(); lead.score_source = q["source"]
        counts[q["source"]] = counts.get(q["source"], 0) + 1
        counts["total"] += 1
    await db.flush()
    return counts


async def qualify_background(lead_ids: List[str], contexts: Dict[str, str] | None = None) -> None:
    """Run qualification in its own session (post-import / post-reply), chunked commits."""
    if not lead_ids:
        return
    try:
        async with SessionLocal() as db:
            for i in range(0, len(lead_ids), 25):
                chunk = lead_ids[i:i + 25]
                rows = (await db.execute(select(Lead).where(Lead.id.in_(chunk)))).scalars().all()
                by_id = {l.id: l for l in rows}
                leads = [by_id[x] for x in chunk if x in by_id]
                await qualify_leads(db, leads, contexts=contexts)
                await db.commit()
    except Exception as e:  # qualification must never break imports/replies
        print(f"[qualification] background scoring failed: {type(e).__name__}: {e}")


def schedule_qualification(lead_ids: List[str], contexts: Dict[str, str] | None = None) -> None:
    if not lead_ids:
        return
    import asyncio
    try:
        asyncio.create_task(qualify_background(list(lead_ids), contexts=contexts))
    except RuntimeError:
        pass
