from __future__ import annotations
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import DemoState, Lead
from .rotation import lead_niche, normalize_niche

REGISTRY_PATH = Path(__file__).resolve().parents[4] / "data" / "businesses_and_demos.json"
_LOCK = threading.Lock()


def _now():
    return datetime.now(timezone.utc)


def load_registry() -> Dict[str, Any]:
    """Load data/businesses_and_demos.json. Missing/corrupt file -> empty registry (never crashes)."""
    try:
        if REGISTRY_PATH.is_file():
            data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("niches"), dict):
                return data
    except Exception:
        pass
    return {"version": 1, "niches": {}}


def validate_registry(data: Any) -> List[str]:
    errors: List[str] = []
    if not isinstance(data, dict):
        return ["registry must be a JSON object"]
    niches = data.get("niches")
    if not isinstance(niches, dict):
        return ["registry.niches must be an object keyed by niche"]
    for niche, entry in niches.items():
        if not isinstance(entry, dict):
            errors.append(f"niches.{niche} must be an object")
            continue
        for demo in entry.get("demos") or []:
            if not isinstance(demo, dict) or not str(demo.get("name") or "").strip() or not str(demo.get("url") or "").strip():
                errors.append(f"niches.{niche}.demos[].name/url are required")
                break
        for comp in entry.get("competitors") or []:
            if not isinstance(comp, dict) or not str(comp.get("competitor_name") or "").strip():
                errors.append(f"niches.{niche}.competitors[].competitor_name is required")
                break
    return errors


def save_registry(data: Dict[str, Any]) -> None:
    errors = validate_registry(data)
    if errors:
        raise ValueError("; ".join(errors))
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY_PATH.with_suffix(".json.tmp")
    with _LOCK:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(REGISTRY_PATH)


def _niche_entry(registry: Dict[str, Any], niche: str) -> Tuple[str, Dict[str, Any]]:
    niches = registry.get("niches") or {}
    want = normalize_niche(niche)
    if want in niches and isinstance(niches[want], dict):
        return want, niches[want]
    if "general" in niches and isinstance(niches["general"], dict):
        return "general", niches["general"]
    return want, {}


def active_demos_for(registry: Dict[str, Any], niche: str) -> Tuple[str, List[Dict[str, Any]]]:
    used, entry = _niche_entry(registry, niche)
    demos = [d for d in (entry.get("demos") or []) if isinstance(d, dict) and d.get("active", True) is not False and d.get("url")]
    return used, demos


async def _demo_state(db: AsyncSession, niche: str) -> DemoState | None:
    return (await db.execute(select(DemoState).where(DemoState.niche == niche))).scalar_one_or_none()


async def assign_demo(db: AsyncSession, niche: str, advance: bool = True,
                      registry: Dict[str, Any] | None = None) -> Tuple[Dict[str, Any] | None, str]:
    """Alternating demo for a niche. advance=False peeks without consuming the rotation."""
    registry = registry if registry is not None else load_registry()
    used, demos = active_demos_for(registry, niche)
    if not demos:
        return None, used
    state = await _demo_state(db, used)
    last = int(state.last_index) if state else -1
    idx = (last + 1) % len(demos)
    if advance:
        if state is None:
            db.add(DemoState(niche=used, last_index=idx))
        else:
            state.last_index = idx
        await db.flush()
    return demos[idx], used


def peek_demo(registry: Dict[str, Any], niche: str, simulated: Dict[str, int]) -> Tuple[Dict[str, Any] | None, str]:
    """Pure preview pick: simulated maps niche -> last used index (advanced locally)."""
    used, demos = active_demos_for(registry, niche)
    if not demos:
        return None, used
    idx = (int(simulated.get(used, -1)) + 1) % len(demos)
    simulated[used] = idx
    return demos[idx], used


def _rating_number(value) -> float:
    m = re.search(r"\d+(?:\.\d+)?", str(value or ""))
    try:
        return float(m.group(0)) if m else 0.0
    except Exception:
        return 0.0


def _competitor_candidates(registry: Dict[str, Any], lead: Lead) -> List[Dict[str, Any]]:
    niche = lead_niche(lead)
    niches = registry.get("niches") or {}
    pool: List[Dict[str, Any]] = []
    for key in (niche, "general"):
        entry = niches.get(key) or {}
        for comp in entry.get("competitors") or []:
            if isinstance(comp, dict) and comp.get("active", True) is not False and comp.get("competitor_name"):
                pool.append(comp)
        if pool:
            break
    city = str(getattr(lead, "city", None) or "").strip().lower()
    pool.sort(key=lambda c: (str(c.get("city") or "").strip().lower() == city, _rating_number(c.get("rating_or_reviews"))), reverse=True)
    return pool


def _lead_city(lead: Lead) -> str:
    if getattr(lead, "city", None):
        return str(lead.city)
    cols = getattr(lead, "raw_columns_json", None) or {}
    for k in ("City", "city", "Location", "location"):
        if cols.get(k):
            return str(cols[k])
    return ""


async def _gemini_pick_competitor(candidates: List[Dict[str, Any]], lead: Lead) -> Dict[str, Any] | None:
    key = (settings.gemini_api_key or "").strip()
    if not settings.gemini_enabled or not key or len(candidates) <= 1:
        return None
    model = (settings.gemini_model or "gemini-2.0-flash").strip()
    rows = [{"index": i, "competitor_name": c.get("competitor_name"), "city": c.get("city"),
             "rating_or_reviews": c.get("rating_or_reviews"), "what_they_have": c.get("what_they_have")}
            for i, c in enumerate(candidates)]
    prompt = ("Pick the single most relevant competitor for this lead. Reply ONLY with JSON {\"index\": <int>}.\n"
              f"Lead niche={lead_niche(lead)} city={_lead_city(lead)}\nCandidates:\n" + json.dumps(rows))
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key},
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"}})
        if r.status_code >= 300:
            return None
        data = r.json() or {}
        text = ((((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])[0].get("text") or "")
        parsed = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
        idx = int(parsed.get("index"))
        return candidates[idx] if 0 <= idx < len(candidates) else None
    except Exception:
        return None


async def competitor_for_lead(db: AsyncSession, lead: Lead, registry: Dict[str, Any] | None = None,
                              use_gemini: bool = True) -> Dict[str, Any] | None:
    registry = registry if registry is not None else load_registry()
    candidates = _competitor_candidates(registry, lead)
    if not candidates:
        return None
    if use_gemini:
        picked = await _gemini_pick_competitor(candidates, lead)
        if picked is not None:
            return picked
    return candidates[0]


def build_registry_workbook(data: Dict[str, Any]) -> bytes:
    """Excel export of the registry: Demos + Competitors sheets."""
    import io
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active; ws.title = "Demos"
    ws.append(["niche", "name", "url", "highlight_feature", "active"])
    for niche, entry in (data.get("niches") or {}).items():
        for d in entry.get("demos") or []:
            ws.append([niche, d.get("name", ""), d.get("url", ""), d.get("highlight_feature", ""), d.get("active", True)])
    ws2 = wb.create_sheet("Competitors")
    ws2.append(["niche", "city", "competitor_name", "website_url", "rating_or_reviews", "what_they_have", "gap_line", "active"])
    for niche, entry in (data.get("niches") or {}).items():
        for c in entry.get("competitors") or []:
            ws2.append([niche, c.get("city", ""), c.get("competitor_name", ""), c.get("website_url", ""),
                        c.get("rating_or_reviews", ""), c.get("what_they_have", ""), c.get("gap_line", ""), c.get("active", True)])
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def parse_registry_workbook(content: bytes) -> Dict[str, Any]:
    """Parse the two-sheet registry workbook back into registry dict form."""
    import io
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    niches: Dict[str, Any] = {}
    def _rows(sheet):
        if sheet not in wb.sheetnames:
            return []
        rows = list(wb[sheet].iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(h).strip() if h is not None else "" for h in rows[0]]
        out = []
        for r in rows[1:]:
            item = {headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))}
            if any(v not in (None, "") for v in item.values()):
                out.append(item)
        return out
    for row in _rows("Demos"):
        niche = normalize_niche(row.get("niche") or "general")
        entry = niches.setdefault(niche, {"label": niche.title(), "demos": [], "competitors": []})
        entry["demos"].append({"name": str(row.get("name") or ""), "url": str(row.get("url") or ""),
                                "highlight_feature": str(row.get("highlight_feature") or ""),
                                "active": bool(row.get("active", True))})
    for row in _rows("Competitors"):
        niche = normalize_niche(row.get("niche") or "general")
        entry = niches.setdefault(niche, {"label": niche.title(), "demos": [], "competitors": []})
        entry["competitors"].append({
            "city": str(row.get("city") or ""), "competitor_name": str(row.get("competitor_name") or ""),
            "website_url": str(row.get("website_url") or ""), "rating_or_reviews": str(row.get("rating_or_reviews") or ""),
            "what_they_have": str(row.get("what_they_have") or ""), "gap_line": str(row.get("gap_line") or ""),
            "active": bool(row.get("active", True))})
    return {"version": 1, "niches": niches}


def demo_variables(demo: Dict[str, Any] | None, competitor: Dict[str, Any] | None) -> Dict[str, str]:
    gap = str((competitor or {}).get("gap_line") or "")
    name = str((competitor or {}).get("competitor_name") or "")
    if name:
        gap = gap.replace("[COMPETITOR_NAME]", name).replace("{competitor_name}", name)
    return {
        "DEMO_NAME": str((demo or {}).get("name") or ""),
        "DEMO_URL": str((demo or {}).get("url") or ""),
        "DEMO_HIGHLIGHT": str((demo or {}).get("highlight_feature") or ""),
        "COMPETITOR_NAME": name,
        "COMPETITOR_EDGE": str((competitor or {}).get("what_they_have") or ""),
        "COMPETITOR_SUMMARY": gap,
    }
