from __future__ import annotations

import re
from typing import Iterable

from ..models import Lead

_TAG_KEYS = {"tags", "tag", "labels", "label"}


def parse_tags(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        items = value
    else:
        items = re.split(r"[,;|]", str(value))
    out, seen = [], set()
    for item in items:
        tag = str(item or "").strip()
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def lead_tags(lead: Lead) -> list[str]:
    tags = parse_tags(getattr(lead, "tags_json", None) or [])
    seen = {t.lower() for t in tags}
    for key, value in (lead.raw_columns_json or {}).items():
        if str(key).strip().lower() in _TAG_KEYS:
            for tag in parse_tags(value):
                if tag.lower() not in seen:
                    seen.add(tag.lower())
                    tags.append(tag)
    return tags


def lead_matches(
    lead: Lead,
    *,
    tier: str | None = None,
    min_score: int | None = None,
    max_score: int | None = None,
    tag: str | None = None,
    niche: str | None = None,
    city: str | None = None,
) -> bool:
    if tier:
        tiers = {t.strip().upper() for t in str(tier).split(",") if t.strip()}
        if tiers and (lead.tier or "").upper() not in tiers:
            return False
    if min_score is not None and (lead.score is None or lead.score < min_score):
        return False
    if max_score is not None and (lead.score is None or lead.score > max_score):
        return False
    if tag:
        wanted = tag.strip().lower()
        if wanted not in {t.lower() for t in lead_tags(lead)}:
            return False
    if niche:
        if (lead.niche or "general").lower() != niche.strip().lower():
            return False
    if city:
        if city.strip().lower() not in (lead.city or "").lower():
            return False
    return True


def filter_leads(leads: Iterable[Lead], **filters) -> list[Lead]:
    return [lead for lead in leads if lead_matches(lead, **filters)]


def has_filters(**filters) -> bool:
    return any(v not in (None, "") for v in filters.values())
