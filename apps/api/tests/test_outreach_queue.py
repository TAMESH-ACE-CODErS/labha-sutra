"""Multi-Channel Free Outreach Queue: import columns, opening lines, queue
messages, manual touches, and the stop-everything gate.

No live sends: WhatsApp/email transports and Gemini are faked.
"""
import asyncio, io, os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_outreach_queue.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from types import SimpleNamespace
from fastapi.testclient import TestClient
from app.main import app
import app.services.alerts as alerts_mod
import app.services.dispatcher as disp
from app.config import settings
import app.services.outreach as outreach

def _poll_job(c, data):
    job_id = data.get('job_id')
    if not job_id:
        return data
    import time as _t
    for _ in range(200):
        job = c.get(f"/send/jobs/{job_id}").json()
        if job.get('status') in ('done','failed','error'):
            return job.get('result') or job
        _t.sleep(0.05)
    return data

H = {'X-API-Key': 'labha-admin-dev-key'}


def _phone(token_int):
    return f"98220{10000 + token_int % 80000}"


def _camp(c, token):
    tenant = c.post('/tenants', json={'name': f'OcTenant {token}'}, headers=H).json()
    camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'OcCamp {token}'}, headers=H).json()
    return tenant, camp


def _lead(c, camp, phone, email, name="Asha Rao", objective="Interested"):
    r = c.post(f"/campaigns/{camp['id']}/leads/single", json={
        'name': name, 'phone': phone, 'country_code': '+91', 'email': email, 'objective': objective,
    }, headers=H)
    assert r.json()['ok'], r.text
    lead = [l for l in c.get(f"/campaigns/{camp['id']}/leads").json() if l['normalized_phone'] == f"+91{phone}"][0]
    return lead


def test_import_demo_observation_profile_columns_and_queue_messages(monkeypatch):
    from openpyxl import Workbook
    token = os.urandom(4).hex()
    n = int(token[:5], 16)
    buf = io.BytesIO()
    wb = Workbook(); ws = wb.active; ws.title = "Leads"
    ws.append(["Name", "Phone", "Email", "Objective", "Demo_URL", "Observation", "Instagram_URL", "LinkedIn_URL"])
    ws.append(["Asha Rao", _phone(n), f"asha-{token}@test.local", "salon owner",
               "https://demo.erstermond.test/asha", "Runs a salon in Pune and posts reels weekly",
               "https://instagram.com/asha.salon", "https://linkedin.com/in/asha"])
    ws.append(["Ravi Shah", _phone(n + 1), f"ravi-{token}@test.local", "clinic owner",
               "https://demo.erstermond.test/ravi", "Dentist with weekend appointment gaps",
               "", "https://linkedin.com/in/ravi"])
    wb.save(buf)
    with TestClient(app) as c:
        tenant, camp = _camp(c, token)
        r = c.post(f"/campaigns/{camp['id']}/leads/import",
                   files={'file': (f'oc-{token}.xlsx', buf.getvalue(),
                                   'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}, headers=H)
        assert r.status_code == 200 and r.json()['imported'] == 2, r.text

        leads = {l['normalized_phone']: l for l in c.get(f"/campaigns/{camp['id']}/leads").json()}
        asha = leads[f"+91{_phone(n)}"]
        assert asha['demo_url'] == "https://demo.erstermond.test/asha"
        assert "salon in Pune" in (asha['observation'] or "")
        assert asha['instagram_url'] == "https://instagram.com/asha.salon"
        assert asha['linkedin_url'] == "https://linkedin.com/in/asha"

        q = c.get(f"/campaigns/{camp['id']}/outreach-queue").json()
        item = [i for i in q['items'] if i['lead']['id'] == asha['id']][0]
        m = item['messages']
        assert item['stop_reason'] is None
        assert m['email']['subject'] and 'demo.erstermond.test/asha' in (m['email']['body'] + (item['lead'].get('opening_line') or ''))
        assert m['whatsapp']['body']
        assert len(m['linkedin']['note']) <= 300
        assert len(m['call']['script']) == 3

        # Manual opening override, then a saved template renders it via [OpeningLine]
        r = c.post(f"/leads/{asha['lead_uid']}/outreach/opening-line",
                   json={'opening_line': 'Saw your Pune salon reels — made you a quick demo.'}, headers=H)
        assert r.json()['opening_line_source'] == 'manual', r.text
        tpl = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': f'OcMail {token}', 'channel': 'EMAIL',
            'subject': 'For [Name]', 'body_template': 'Hi [Name], [OpeningLine] Demo: [Demo_URL]',
            'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        q2 = c.get(f"/campaigns/{camp['id']}/outreach-queue", params={'email_template_id': tpl['id']}).json()
        item2 = [i for i in q2['items'] if i['lead']['id'] == asha['id']][0]
        assert 'Saw your Pune salon reels' in item2['messages']['email']['body'], item2['messages']['email']
        assert 'demo.erstermond.test/asha' in item2['messages']['email']['body']


def test_opening_line_rules_and_gemini_fake(monkeypatch):
    lead = SimpleNamespace(raw_columns_json={"Name": "Asha Rao"}, observation="Runs a salon in Pune",
                           demo_url="https://demo.test/asha", opening_line=None)
    line = outreach.rules_opening_line(lead)
    assert "Asha" in line and "salon in Pune" in line and "demo.test/asha" in line, line

    class FakeResp:
        status_code = 200
        text = ""
        def __init__(self, text):
            self._text = text
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": self._text}]}}]}
    class FakeClient:
        response_text = '[{"lead_uid":"u1","opening_line":"Loved the Pune salon reels — demo inside."}]'
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, params=None, json=None):
            return FakeResp(type(self).response_text)

    from app.config import settings
    monkeypatch.setattr(outreach.httpx, 'AsyncClient', FakeClient)
    monkeypatch.setattr(settings, 'gemini_api_key', 'test-key')
    out = asyncio.run(outreach._gemini_opening_lines([{"lead_uid": "u1", "name": "Asha", "observation": "salon", "demo_url": "https://d.test"}]))
    assert out and 'salon reels' in out['u1'], out
    FakeClient.response_text = 'not json at all'
    assert asyncio.run(outreach._gemini_opening_lines([{"lead_uid": "u1"}])) is None


def test_manual_touch_and_call_outcome_stop_gate(monkeypatch):
    token = os.urandom(4).hex(); n = int(token[:5], 16)
    with TestClient(app) as c:
        tenant, camp = _camp(c, token)
        lead = _lead(c, camp, _phone(n), f"touch-{token}@test.local")
        r = c.post(f"/leads/{lead['lead_uid']}/outreach/touch", json={'channel': 'INSTAGRAM', 'sent': True}, headers=H)
        assert r.status_code == 200 and r.json()['status'] == 'SENT', r.text
        r = c.post(f"/leads/{lead['lead_uid']}/outreach/touch", json={'channel': 'CALL', 'outcome': 'Whatever'}, headers=H)
        assert r.status_code == 400, r.text
        r = c.post(f"/leads/{lead['lead_uid']}/outreach/touch", json={'channel': 'CALL', 'outcome': 'Not Interested'}, headers=H)
        assert r.status_code == 200 and 'call_not_interested' in (r.json().get('stop_reason') or ''), r.text
        r = c.post(f"/leads/{lead['lead_uid']}/outreach/touch", json={'channel': 'LINKEDIN', 'sent': True}, headers=H)
        assert r.status_code == 409, r.text  # stopped: no further touches on any channel


def test_stop_reply_blocks_manual_and_automated(monkeypatch):
    token = os.urandom(4).hex(); n = int(token[:5], 16)
    phone = _phone(n)
    async def fake_wa(payload):
        return {"ok": True, "event_type": "SENT"}
    async def fake_mail(payload):
        return {"ok": True}
    monkeypatch.setattr(alerts_mod, 'send_whatsapp', fake_wa)
    monkeypatch.setattr(alerts_mod, 'send_email', fake_mail)
    calls = []
    async def fake_sender(payload):
        calls.append(payload)
        return {"ok": True, "provider": "fake_wa", "event_type": "SENT"}
    monkeypatch.setitem(disp.CHANNEL_SENDERS, 'WHATSAPP', fake_sender)
    async def _no_interval(db, channel):
        return {'channel': channel, 'min_delay_sec': 0, 'max_delay_sec': 0, 'source': 'test', 'warnings': [], 'defaults': {'min_delay_sec': 0, 'max_delay_sec': 0}}
    monkeypatch.setattr(disp, 'get_send_interval', _no_interval)
    monkeypatch.setattr(settings, 'whatsapp_min_delay_sec', 0)
    monkeypatch.setattr(settings, 'whatsapp_max_delay_sec', 0)

    with TestClient(app) as c:
        tenant, camp = _camp(c, token)
        lead = _lead(c, camp, phone, f"stop-{token}@test.local")
        tpl = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': f'StopTpl {token}', 'channel': 'WHATSAPP',
            'body_template': 'Hi [Name]', 'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        r = c.post(f"/leads/{lead['lead_uid']}/outreach/touch", json={'channel': 'INSTAGRAM', 'sent': True}, headers=H)
        assert r.status_code == 200, r.text

        r = c.post('/webhooks/waha', json={
            "event": "message", "session": "default",
            "payload": {"id": f"stop-{token}", "chatId": f"91{phone}@c.us", "fromMe": False, "body": "STOP"},
        })
        assert r.status_code == 200 and r.json()['matched'] is True, r.text

        r = c.post(f"/leads/{lead['lead_uid']}/outreach/touch", json={'channel': 'LINKEDIN', 'sent': True}, headers=H)
        assert r.status_code == 409, r.text

        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl['id'], 'dry_run': False, 'confirm': True, 'force': True,
            'check_whatsapp': False,
        }, headers=H)
        d = _poll_job(c, r.json())
        assert d['sent'] == 0 and d.get('skipped_stopped', 0) >= 1, d
        assert calls == [], calls


def test_send_lead_uids_subset_only(monkeypatch):
    token = os.urandom(4).hex(); n = int(token[:5], 16)
    calls = []
    async def fake_sender(payload):
        calls.append(payload)
        return {"ok": True, "provider": "fake_wa", "event_type": "SENT"}
    monkeypatch.setitem(disp.CHANNEL_SENDERS, 'WHATSAPP', fake_sender)
    async def _no_interval(db, channel):
        return {'channel': channel, 'min_delay_sec': 0, 'max_delay_sec': 0, 'source': 'test', 'warnings': [], 'defaults': {'min_delay_sec': 0, 'max_delay_sec': 0}}
    monkeypatch.setattr(disp, 'get_send_interval', _no_interval)
    monkeypatch.setattr(settings, 'whatsapp_min_delay_sec', 0)
    monkeypatch.setattr(settings, 'whatsapp_max_delay_sec', 0)
    with TestClient(app) as c:
        tenant, camp = _camp(c, token)
        l1 = _lead(c, camp, _phone(n), f"one-{token}@test.local")
        l2 = _lead(c, camp, _phone(n + 5), f"two-{token}@test.local")
        tpl = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': f'SubsetTpl {token}', 'channel': 'WHATSAPP',
            'body_template': 'Hi [Name]', 'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl['id'], 'dry_run': False, 'confirm': True, 'force': True,
            'check_whatsapp': False,
            'lead_uids': [l1['lead_uid']],
        }, headers=H)
        assert r.status_code == 200
        d = _poll_job(c, r.json())
        assert d['sent'] == 1, d
        assert [p['to_phone'] for p in calls] == [f"+91{_phone(n)}"]
