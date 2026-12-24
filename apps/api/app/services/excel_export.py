from __future__ import annotations
import io
from datetime import datetime, timezone
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import Campaign, Event, Lead
from ..security import sanitize_export_cell


def _safe(v):
    return sanitize_export_cell(v) if isinstance(v, str) else v

GREEN = PatternFill("solid", fgColor="C6EFCE")
AMBER = PatternFill("solid", fgColor="FFEB9C")
RED = PatternFill("solid", fgColor="FFC7CE")
GRAY = PatternFill("solid", fgColor="D9D9D9")
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(color="FFFFFF", bold=True)
TITLE_FONT = Font(size=16, bold=True)


def _lead_name(lead: Lead) -> str:
    cols = lead.raw_columns_json or {}
    return str(cols.get("Name") or cols.get("name") or cols.get("Company") or cols.get("company") or "")


async def _latest_statuses(db: AsyncSession, leads: List[Lead]) -> Dict[str, str]:
    if not leads:
        return {}
    ids = [l.id for l in leads]
    rows = (await db.execute(select(Event.lead_id, Event.event_type)
                             .where(Event.lead_id.in_(ids)).order_by(Event.created_at.desc()))).all()
    out: Dict[str, str] = {}
    for lead_id, etype in rows:
        out.setdefault(lead_id, str(etype))
    return out


def _col(headers: List[str], name: str) -> str:
    return get_column_letter(headers.index(name) + 1)


async def build_campaign_workbook(db: AsyncSession, campaign: Campaign) -> bytes:
    """Regenerate the smart workbook from SQLite (source of truth) on every call."""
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
    tier_col = _col(headers, "Tier"); status_col = _col(headers, "Status")
    intervention_col = _col(headers, "Needs Intervention")

    wb = Workbook()
    wb.calculation = CalcProperties(fullCalcOnLoad=True)
    ws_dash = wb.active
    ws_dash.title = "Dashboard & Rules"
    ws = wb.create_sheet("Leads")

    # ---- Leads sheet (raw columns intact + calculated) ----
    for c, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c, value=_safe(h))
        cell.fill = HEADER_FILL; cell.font = HEADER_FONT
    for r, lead in enumerate(leads, start=2):
        cols = lead.raw_columns_json or {}
        for c, h in enumerate(raw_headers, start=1):
            ws.cell(row=r, column=c, value=_safe(cols.get(h)))
        last = lead.last_event_at.strftime("%Y-%m-%d %H:%M") if lead.last_event_at else ""
        values = [lead.normalized_phone or lead.raw_phone or "", lead.email or "",
                  statuses.get(lead.id, "PENDING"), lead.tier or "UNSCORED", lead.score,
                  lead.owner or "Unassigned", bool(lead.needs_intervention),
                  lead.suggested_next_action or "", lead.score_reason or "", last]
        values += [fn(lead) for n, fn in extra_defs if n in extra_headers]
        for j, v in enumerate(values):
            ws.cell(row=r, column=raw_headers.__len__() + 1 + j, value=_safe(v))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(leads) + 1}"

    # Conditional formatting: tier colours + intervention + key statuses
    tier_range = f"{tier_col}2:{tier_col}{len(leads) + 1}"
    ws.conditional_formatting.add(tier_range, CellIsRule(operator="equal", formula=['"HOT"'], fill=GREEN))
    ws.conditional_formatting.add(tier_range, CellIsRule(operator="equal", formula=['"WARM"'], fill=AMBER))
    ws.conditional_formatting.add(tier_range, CellIsRule(operator="equal", formula=['"COLD"'], fill=GRAY))
    ws.conditional_formatting.add(tier_range, CellIsRule(operator="equal", formula=['"DO_NOT_CONTACT"'], fill=RED))
    ws.conditional_formatting.add(f"{intervention_col}2:{intervention_col}{len(leads) + 1}",
                                  CellIsRule(operator="equal", formula=["TRUE"], fill=RED))
    status_range = f"{status_col}2:{status_col}{len(leads) + 1}"
    ws.conditional_formatting.add(status_range, CellIsRule(operator="equal", formula=['"REPLIED"'], fill=GREEN))
    ws.conditional_formatting.add(status_range, CellIsRule(operator="equal", formula=['"FAILED"'], fill=RED))
    ws.conditional_formatting.add(status_range, CellIsRule(operator="equal", formula=['"SKIPPED_OPT_OUT"'], fill=GRAY))

    # ---- Dashboard & Rules sheet ----
    ws_dash["A1"] = f"Labha Sutra — {campaign.name}"; ws_dash["A1"].font = TITLE_FONT
    ws_dash["A2"] = "Generated from the live database. KPIs below are live Excel formulas over the Leads sheet — values calculate when this file opens in Excel/LibreOffice."
    ws_dash["A2"].alignment = Alignment(wrap_text=True)
    ws_dash["A3"] = "Erster Mond  •  https://erster-mond.vercel.app/  •  Contact: https://erster-mond.vercel.app/contact"

    legend = [
        ("Green", GREEN, "HOT / Replied Positive"),
        ("Amber", AMBER, "WARM / Follow-Up Due"),
        ("Red", RED, "NEEDS INTERVENTION / Failed / Bounced"),
        ("Gray", GRAY, "COLD / Opted Out / STOP"),
    ]
    ws_dash["A5"] = "Rules & Legend"; ws_dash["A5"].font = Font(bold=True, size=13)
    ws_dash["A6"] = "Colour"; ws_dash["B6"] = "Meaning"; ws_dash["A6"].font = HEADER_FONT; ws_dash["B6"].font = HEADER_FONT
    ws_dash["A6"].fill = HEADER_FILL; ws_dash["B6"].fill = HEADER_FILL
    for i, (label, fill, meaning) in enumerate(legend, start=7):
        ws_dash.cell(row=i, column=1, value=label).fill = fill
        ws_dash.cell(row=i, column=2, value=meaning)
    rules = [
        f"Safe-sending: email daily cap {settings.email_daily_cap} (warn at {settings.email_daily_warn}), "
        f"warm-up {'on' if settings.email_warmup_mode else 'off'}, pacing {int(settings.email_min_delay_sec)}–{int(settings.email_max_delay_sec)}s between live emails.",
        f"Opt-out footer: “{settings.opt_out_footer}” — STOP replies are suppressed automatically and never messaged again.",
        "HOT = score ≥70 or positive/pricing/demo reply (human follow-up due); WARM = follow up in 2–3 days; "
        "COLD = nurture/wait; DO_NOT_CONTACT = opted out.",
        "Needs Intervention = a human must take over (Take Over button in Labha Sutra pauses the bot for that lead).",
    ]
    r = 12
    ws_dash.cell(row=r, column=1, value="Safe-sending & status rules").font = Font(bold=True, size=13)
    for line in rules:
        r += 1
        c = ws_dash.cell(row=r, column=1, value=f"• {line}")
        c.alignment = Alignment(wrap_text=True)
        ws_dash.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)

    kpi_start = r + 2
    ws_dash.cell(row=kpi_start, column=1, value="Live KPI Summary (formulas)").font = Font(bold=True, size=13)
    kpis = [
        ("Total Leads", f"=COUNTA(Leads!${tier_col}:${tier_col})-1"),
        ("HOT", f'=COUNTIF(Leads!${tier_col}:${tier_col},"HOT")'),
        ("WARM", f'=COUNTIF(Leads!${tier_col}:${tier_col},"WARM")'),
        ("COLD", f'=COUNTIF(Leads!${tier_col}:${tier_col},"COLD")'),
        ("DO_NOT_CONTACT", f'=COUNTIF(Leads!${tier_col}:${tier_col},"DO_NOT_CONTACT")'),
        ("Sent", f'=COUNTIF(Leads!${status_col}:${status_col},"SENT")+COUNTIF(Leads!${status_col}:${status_col},"DELIVERED")'),
        ("Replied", f'=COUNTIF(Leads!${status_col}:${status_col},"REPLIED")'),
        ("Failed", f'=COUNTIF(Leads!${status_col}:${status_col},"FAILED")'),
        ("Opted Out", f'=COUNTIF(Leads!${status_col}:${status_col},"SKIPPED_OPT_OUT")'),
        ("Needs Intervention", f'=COUNTIF(Leads!${intervention_col}:${intervention_col},TRUE)'),
    ]
    ws_dash.cell(row=kpi_start + 1, column=1, value="Metric").font = HEADER_FONT
    ws_dash.cell(row=kpi_start + 1, column=2, value="Count").font = HEADER_FONT
    for i, (label, formula) in enumerate(kpis):
        ws_dash.cell(row=kpi_start + 2 + i, column=1, value=label)
        ws_dash.cell(row=kpi_start + 2 + i, column=2, value=formula)

    # Helper tables feeding the charts (also formula-driven)
    helper_row = kpi_start + 2 + len(kpis) + 1
    ws_dash.cell(row=helper_row, column=1, value="Status").font = HEADER_FONT
    ws_dash.cell(row=helper_row, column=2, value="Count").font = HEADER_FONT
    status_labels = ["PENDING", "SENT", "DELIVERED", "READ", "REPLIED", "FAILED", "INVALID_PHONE", "SKIPPED_OPT_OUT"]
    for i, label in enumerate(status_labels):
        ws_dash.cell(row=helper_row + 1 + i, column=1, value=label)
        ws_dash.cell(row=helper_row + 1 + i, column=2, value=f'=COUNTIF(Leads!${status_col}:${status_col},"{label}")')
    tier_helper_row = helper_row
    ws_dash.cell(row=tier_helper_row, column=4, value="Tier").font = HEADER_FONT
    ws_dash.cell(row=tier_helper_row, column=5, value="Count").font = HEADER_FONT
    for i, label in enumerate(["HOT", "WARM", "COLD", "DO_NOT_CONTACT", "UNSCORED"]):
        ws_dash.cell(row=tier_helper_row + 1 + i, column=4, value=label)
        ws_dash.cell(row=tier_helper_row + 1 + i, column=5, value=f'=COUNTIF(Leads!${tier_col}:${tier_col},"{label}")')

    bar = BarChart()
    bar.title = "Leads by Status"
    bar_data = Reference(ws_dash, min_col=2, min_row=helper_row, max_row=helper_row + len(status_labels))
    bar_cats = Reference(ws_dash, min_col=1, min_row=helper_row + 1, max_row=helper_row + len(status_labels))
    bar.add_data(bar_data, titles_from_data=True)
    bar.set_categories(bar_cats)
    bar.height = 7; bar.width = 13
    ws_dash.add_chart(bar, f"A{helper_row + len(status_labels) + 2}")

    pie = PieChart()
    pie.title = "Leads by Tier"
    pie_data = Reference(ws_dash, min_col=5, min_row=tier_helper_row, max_row=tier_helper_row + 5)
    pie_cats = Reference(ws_dash, min_col=4, min_row=tier_helper_row + 1, max_row=tier_helper_row + 5)
    pie.add_data(pie_data, titles_from_data=True)
    pie.set_categories(pie_cats)
    pie.height = 7; pie.width = 13
    ws_dash.add_chart(pie, f"A{helper_row + len(status_labels) + 18}")

    ws_dash.column_dimensions["A"].width = 34
    ws_dash.column_dimensions["B"].width = 46
    ws_dash.column_dimensions["C"].width = 14
    ws_dash.column_dimensions["D"].width = 18
    ws_dash.column_dimensions["E"].width = 12
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 18

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
