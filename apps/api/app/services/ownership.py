from __future__ import annotations
from typing import Dict, Any, List
import json

DEFAULT_OWNERSHIP = {
    "lead_uid": "BOT",
    "Name": "BOTH",
    "Phone": "BOTH",
    "Email": "BOTH",
    "Offer": "BOTH",
    "status_color": "BOT",
    "human_lock": "BOTH",
    "last_event_at": "BOT",
    "notes": "USER",
    "custom_quote": "USER",
    "negotiation_status": "USER",
}

def merge_ownership(existing: Dict[str, str] | None, columns: List[str]) -> Dict[str, str]:
    out = dict(DEFAULT_OWNERSHIP)
    if existing:
        for k, v in existing.items():
            if str(v).upper() in {"BOT", "USER", "BOTH"}:
                out[str(k)] = str(v).upper()
    for c in columns:
        if c not in out:
            out[c] = "BOTH"
    return out

def can_bot_write(column: str, ownership: Dict[str, str] | None, human_lock: bool = False) -> bool:
    owner = (ownership or {}).get(column) or (ownership or {}).get(column.lower()) or DEFAULT_OWNERSHIP.get(column) or "BOTH"
    owner = str(owner).upper()
    if owner == "USER":
        return False
    if owner == "BOTH" and human_lock:
        return False
    # BOT always writable by bot
    return True


def generate_apps_script(sheet_id: str, api_base: str, api_key_placeholder: str, ownership: Dict[str, str]) -> str:
    ownership_json = json.dumps(ownership, indent=2)
    return f"""/** 
 * Labha Sutra - Google Sheets glue (generated)
 * Tabs: Overview & Visuals, Leads, Instructions
 * Ownership rules are enforced for BOT/USER/BOTH columns.
 */
const LABHA_API_BASE = '{api_base}';
const LABHA_API_KEY = '{api_key_placeholder}';
const SHEET_ID = '{sheet_id}';
const OWNERSHIP = {ownership_json};

function onOpen() {{
  SpreadsheetApp.getUi()
    .createMenu('Labha Sutra')
    .addItem('Setup / Refresh Tabs', 'setupTabs')
    .addItem('Sync colors', 'syncColors')
    .addItem('Push selected row lock', 'pushSelectedLock')
    .addItem('Sync booked appointments to Calendar', 'syncBookedToCalendar')
    .addToUi();
}}

function setupTabs() {{
  const ss = SpreadsheetApp.getActive();
  let leads = ss.getSheetByName('Leads');
  if (!leads) leads = ss.insertSheet('Leads');
  let overview = ss.getSheetByName('Overview & Visuals');
  if (!overview) overview = ss.insertSheet('Overview & Visuals');
  let instr = ss.getSheetByName('Instructions');
  if (!instr) instr = ss.insertSheet('Instructions');

  // Leads headers
  const headers = ['lead_uid','Name','Phone','Email','Offer','status_color','human_lock','last_event_at','notes'];
  if (leads.getLastRow() === 0) {{
    leads.getRange(1,1,1,headers.length).setValues([headers]);
    leads.getRange(2,1,1,headers.length).setValues([headers.map(h => OWNERSHIP[h] ? ('owner: ' + OWNERSHIP[h]) : 'owner: BOTH')]);
    leads.setFrozenRows(2);
  }}
  // protect BOT columns
  const headerRow = leads.getRange(1,1,1,Math.max(leads.getLastColumn(), headers.length)).getValues()[0];
  headerRow.forEach((h,i) => {{
    const name = String(h||'').trim();
    const owner = (OWNERSHIP[name] || 'BOTH').toUpperCase();
    if (owner === 'BOT' && name) {{
      const range = leads.getRange(2, i+1, Math.max(leads.getMaxRows()-1, 10), 1);
      const prot = range.protect().setDescription('Labha Sutra BOT column: ' + name);
      prot.setWarningOnly(true); // warning-only so admins can fix; bot treats as source of truth
    }}
  }});

  // Instructions
  instr.clear();
  instr.getRange(1,1,6,2).setValues([
    ['Labha Sutra - Instructions', ''],
    ['Colors', 'RED = do not auto-message / rejected or opted out. YELLOW = warm follow-up. GREEN = hot / human attention needed.'],
    ['Human Lock', 'Set human_lock to TRUE (or GREEN/RED) when a human takes over. Bot will skip locked rows.'],
    ['Ownership: BOT', 'Auto-maintained by Labha Sutra (lead_uid, status_color, last_event_at). Do not manually edit.'],
    ['Ownership: USER', 'Never overwritten by bot (notes, custom_quote, negotiation_status).'],
    ['Ownership: BOTH', 'Bot may fill initial value; if you edit or lock the row, bot stops overwriting.'],
  ]);
  instr.setColumnWidth(1, 180); instr.setColumnWidth(2, 700);

  // Overview
  overview.clear();
  overview.getRange(1,1,5,2).setValues([
    ['Metric','Value'],
    ['Total Leads','=COUNTA(Leads!A3:A)'],
    ['Green (Hot)','=COUNTIF(Leads!F3:F,"GREEN")'],
    ['Yellow (Warm)','=COUNTIF(Leads!F3:F,"YELLOW")'],
    ['Red (Stop/Rejected)','=COUNTIF(Leads!F3:F,"RED")']
  ]);
  // charts
  const charts = overview.getCharts();
  charts.forEach(c => overview.removeChart(c));
  const chart = overview.newChart()
    .asColumnChart()
    .addRange(overview.getRange('A2:B5'))
    .setPosition(2,4,0,0)
    .setOption('title','Lead Status Breakdown')
    .setOption('legend',{{position:'none'}})
    .setOption('colors',['#10B981'])
    .build();
  overview.insertChart(chart);
  overview.getRange('A7').setValue('Lead Leakage Value (INR) - update from Labha Sutra dashboard/report export.');
}}

function onEdit(e) {{
  try {{
    if (!e || !e.range) return;
    const sheet = e.range.getSheet();
    if (sheet.getName() !== 'Leads') return;
    const headers = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0];
    const colName = String(headers[e.range.getColumn() - 1] || '').trim();
    const owner = (OWNERSHIP[colName] || 'BOTH').toUpperCase();
    // If user edits a BOTH column, auto-set human_lock TRUE to prevent bot overwrite
    if (owner === 'BOTH' && ['human_lock','status_color','lead_uid','last_event_at'].indexOf(colName) === -1) {{
      const lockIdx = headers.findIndex(h => String(h).trim().toLowerCase() === 'human_lock');
      if (lockIdx >= 0) sheet.getRange(e.range.getRow(), lockIdx+1).setValue(true);
    }}
    if (['status_color','human_lock','notes'].indexOf(colName.toLowerCase()) === -1 && owner !== 'BOTH') return;
    const row = e.range.getRow(); if (row <= 2) return;
    const rowValues = sheet.getRange(row, 1, 1, sheet.getLastColumn()).getValues()[0];
    const record = {{}}; headers.forEach((h, i) => record[String(h).trim()] = rowValues[i]);
    const leadUid = record['lead_uid']; if (!leadUid) return;
    const status = String(record['status_color'] || 'NONE').toUpperCase();
    const humanLock = String(record['human_lock']).toLowerCase() === 'true' || record['human_lock'] === true;
    pushLock(String(leadUid), humanLock, status, String(record['notes'] || ''));
    colorRow(sheet, row, status);
  }} catch (err) {{ console.log('Labha Sutra onEdit error: ' + err); }}
}}

function pushLock(leadUid, humanLock, statusColor, note) {{
  const url = (LABHA_API_BASE.endsWith('/') ? LABHA_API_BASE.slice(0,-1) : LABHA_API_BASE) + '/leads/' + encodeURIComponent(leadUid) + '/lock';
  const options = {{
    method: 'patch', contentType: 'application/json',
    headers: {{ 'X-API-Key': LABHA_API_KEY }},
    payload: JSON.stringify({{ human_lock: humanLock, status_color: statusColor, note: note }}),
    muteHttpExceptions: true,
  }};
  const res = UrlFetchApp.fetch(url, options);
  return res.getContentText();
}}

function syncColors() {{
  const sheet = SpreadsheetApp.getActive().getSheetByName('Leads') || SpreadsheetApp.getActiveSheet();
  const values = sheet.getDataRange().getValues(); if (values.length < 2) return;
  const headers = values[0].map(h => String(h).trim().toLowerCase());
  const statusIdx = headers.indexOf('status_color'); if (statusIdx === -1) return;
  for (let i = 2; i < values.length; i++) colorRow(sheet, i + 1, String(values[i][statusIdx] || 'NONE').toUpperCase());
}}

function colorRow(sheet, row, status) {{
  const range = sheet.getRange(row, 1, 1, Math.max(sheet.getLastColumn(), 1));
  let color = '#ffffff';
  if (status === 'RED') color = '#f4cccc';
  if (status === 'YELLOW') color = '#fff2cc';
  if (status === 'GREEN') color = '#d9ead3';
  range.setBackground(color);
}}

function pushSelectedLock() {{
  const sheet = SpreadsheetApp.getActiveSheet();
  const row = sheet.getActiveRange().getRow(); if (row <= 2) return;
  const headers = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0].map(h => String(h).trim());
  const rowValues = sheet.getRange(row, 1, 1, sheet.getLastColumn()).getValues()[0];
  const record = {{}}; headers.forEach((h, i) => record[h] = rowValues[i]);
  const leadUid = record['lead_uid']; if (!leadUid) {{ SpreadsheetApp.getUi().alert('No lead_uid found.'); return; }}
  const status = String(record['status_color'] || 'NONE').toUpperCase();
  const humanLock = String(record['human_lock']).toLowerCase() === 'true' || record['human_lock'] === true;
  SpreadsheetApp.getUi().alert('Labha Sutra: ' + pushLock(String(leadUid), humanLock, status, String(record['notes'] || '')));
}}

function syncBookedToCalendar() {{
  // Optional hook: pull BOOKED trackers from Labha Sutra and create Calendar events.
  const cal = CalendarApp.getDefaultCalendar();
  const res = UrlFetchApp.fetch(LABHA_API_BASE + '/trackers?status=BOOKED', {{
    headers: {{ 'X-API-Key': LABHA_API_KEY }}, muteHttpExceptions: true
  }});
  if (res.getResponseCode() !== 200) throw new Error('Could not fetch booked trackers');
  const items = JSON.parse(res.getContentText()).trackers || [];
  let created = 0;
  items.forEach(function(t) {{
    if (!t.appointment_at || cal.getEvents(new Date(t.appointment_at), new Date(new Date(t.appointment_at).getTime() + 60000)).length) return;
    cal.createEvent('Labha Sutra follow-up: ' + t.name, new Date(t.appointment_at),
      new Date(new Date(t.appointment_at).getTime() + 30 * 60000), {{ description: String(t.notes || '') }});
    created++;
  }});
  SpreadsheetApp.getUi().alert('Created ' + created + ' calendar event(s).');
}}
"""
