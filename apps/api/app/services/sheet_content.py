# (kept simple) instructions for generated sheet
SHEET_INSTRUCTIONS = """
Labha Sutra — Sheet Instructions

Tabs:
- Overview & Visuals: summary counts + charts. Lead Leakage Value (INR) should be pasted/exported from Labha Sutra dashboard.
- Leads: working lead rows. Do not rename lead_uid.
- Instructions: this guide.

Colors:
- RED (#f4cccc): opted out / rejected / do-not-auto-message.
- YELLOW (#fff2cc): warm lead, needs follow-up.
- GREEN (#d9ead3): hot lead / human attention needed.

Human Lock:
- Set human_lock = TRUE when a human is handling the lead. Bot will skip locked rows.
- Editing a BOTH-owned column can auto-lock the row (Apps Script).

Column ownership:
- BOT: system-owned (lead_uid, status_color, last_event_at). Bot may overwrite.
- USER: human-owned (notes, custom_quote, negotiation_status). Bot must never overwrite.
- BOTH: bot can fill initial value; user edits/lock take precedence.

Safety:
- Always run Dry-Run in Labha Sutra before real sends.
- Real sends require confirm=true and a configured channel adapter.
"""
