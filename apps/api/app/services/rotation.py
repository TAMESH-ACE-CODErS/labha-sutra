from __future__ import annotations
import random
import re
from typing import Any, Dict, List

ROTATION_MODES = ("single", "random", "weighted", "sequence")


def normalize_niche(value) -> str:
    s = re.sub(r"\s+", "-", str(value or "").strip().lower())
    s = re.sub(r"[^a-z0-9_-]", "", s)
    return s or "general"


def lead_niche(lead) -> str:
    niche = getattr(lead, "niche", None)
    if niche:
        return normalize_niche(niche)
    cols = getattr(lead, "raw_columns_json", None) or {}
    for key in ("Niche", "niche", "Business Type", "business_type", "Category", "category", "Industry", "industry"):
        if cols.get(key):
            return normalize_niche(cols[key])
    return "general"


def channels_of(template) -> set:
    chans = getattr(template, "channels_json", None) or ([template.channel] if getattr(template, "channel", None) else [])
    return {str(c).upper() for c in chans}


def is_pool_active(t) -> bool:
    return bool(getattr(t, "is_active", True)) and getattr(t, "deleted_at", None) is None


def pool_for_templates(templates: List[Any], channel: str, niche: str) -> List[Any]:
    """Active templates serving `channel` for this niche, falling back to general."""
    ch = (channel or "").upper()
    want = normalize_niche(niche)
    matched = [t for t in templates if is_pool_active(t) and ch in channels_of(t) and normalize_niche(getattr(t, "niche", "general")) == want]
    if matched:
        return matched
    return [t for t in templates if is_pool_active(t) and ch in channels_of(t)
            and normalize_niche(getattr(t, "niche", "general")) == "general"]


def pool_weight_totals(templates: List[Any]) -> Dict[str, int]:
    """Active weight sums grouped by (primary channel, niche) for UI/backend validation."""
    totals: Dict[str, int] = {}
    for t in templates:
        if not is_pool_active(t):
            continue
        ch = str(getattr(t, "channel", "WHATSAPP") or "WHATSAPP").upper()
        key = f"{ch}|{normalize_niche(getattr(t, 'niche', 'general'))}"
        try:
            w = int(getattr(t, "weight_pct", 100) or 0)
        except (TypeError, ValueError):
            w = 0
        totals[key] = totals.get(key, 0) + max(0, w)
    return totals


def select_template(pool: List[Any], mode: str, anchor=None, rng: random.Random | None = None,
                    sequence_step_needed: int = 1):
    """Pick one template from the pool. Returns (template|None, warning|None)."""
    if not pool:
        return None, "NO_TEMPLATE_FOR_NICHE: no active template for this channel/niche (add a general template)"
    rng = rng or random
    mode = (mode or "single").lower()
    if mode == "single":
        if anchor is not None and anchor in pool:
            return anchor, None
        return (anchor if anchor is not None else pool[0]), None
    if mode == "random":
        return rng.choice(pool), None
    if mode == "weighted":
        weights = []
        for t in pool:
            try:
                weights.append(max(0, int(getattr(t, "weight_pct", 100) or 0)))
            except (TypeError, ValueError):
                weights.append(0)
        if sum(weights) <= 0:
            return rng.choice(pool), "WEIGHTS_SUM_ZERO: all pool weights are 0 — fell back to uniform random"
        return rng.choices(pool, weights=weights)[0], None
    if mode == "sequence":
        ordered = sorted(pool, key=lambda t: int(getattr(t, "sequence_step", 1) or 1))
        for t in ordered:
            if int(getattr(t, "sequence_step", 1) or 1) == sequence_step_needed:
                return t, None
        later = [t for t in ordered if int(getattr(t, "sequence_step", 1) or 1) > sequence_step_needed]
        if later:
            return later[0], None
        return ordered[-1], None  # exhausted sequence: reuse final step
    return select_template(pool, "single", anchor=anchor, rng=rng)
