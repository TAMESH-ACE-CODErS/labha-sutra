from __future__ import annotations

import csv
import io
from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Campaign, Lead
from ..security import sanitize_export_cell
from .excel_export import _latest_statuses


def _safe(v):
    return sanitize_export_cell(v) if isinstance(v, str) else v


async def build_campaign_csv(db: AsyncSession, campaign: Campaign) -> bytes:
    """One-click CSV mirroring the XLSX export columns/order (UTF-8 BOM for Excel)."""
    leads = (await db.execute(select(Lead).where(Lead.campaign_id == campaign.id)
                              .order_by(Lead.created_at.asc()))).scalars().all()
    statuses = await _latest_statuses(db, leads)

    raw_headers: List[str] = []
    for lead in leads:
        for k in (lead.raw_columns_json or {}).keys():
            if k not in raw_headers:
                raw_headers.append(str(k))
    calc_headers = ["Normalized Phone", "Email", "Status", "Tier", "Score", "Owner",
                    "Needs Intervention", "Suggested Next Action", "Score Reason", "Last Event"]
    extra_defs = [
        ("Demo URL", lambda l: l.demo_url or ""),
        ("Observation", lambda l: l.observation or ""),
        ("Instagram URL", lambda l: l.instagram_url or ""),
        ("LinkedIn URL", lambda l: l.linkedin_url or ""),
        ("Opening Line", lambda l: l.opening_line or ""),
        ("Outreach Stopped", lambda l: bool(l.outreach_stopped_at)),
    ]
    extra_headers = [n for n, _f in extra_defs if n not in raw_headers and n not in calc_headers]
    headers = raw_headers + calc_headers + extra_headers

    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow([_safe(h) for h in headers])
    for lead in leads:
        cols = lead.raw_columns_json or {}
        last = lead.last_event_at.strftime("%Y-%m-%d %H:%M") if lead.last_event_at else ""
        values = [lead.normalized_phone or lead.raw_phone or "", lead.email or "",
                  statuses.get(lead.id, "PENDING"), lead.tier or "UNSCORED", lead.score,
                  lead.owner or "Unassigned", bool(lead.needs_intervention),
                  lead.suggested_next_action or "", lead.score_reason or "", last]
        values += [fn(lead) for n, fn in extra_defs if n in extra_headers]
        row: List[Any] = [cols.get(h, "") for h in raw_headers] + values
        w.writerow(["" if v is None else _safe(v) for v in row])
    return buf.getvalue().encode("utf-8-sig")
