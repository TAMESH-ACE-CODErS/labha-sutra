"""Operator features: qualification (rules+Gemini fallback), SMS providers,
WAHA inbound webhooks -> alerts/takeover, and smart Excel export.

No live sends: every external transport (WAHA notify, Gemini, SMS gateways)
is faked via monkeypatch.
"""
import asyncio, io, os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_operator_features.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
import app.services.alerts as alerts_mod
import app.services.qualification as qual

H = {'X-API-Key': 'labha-admin-dev-key'}


def _make_lead(c, token, phone, email, objective="Need a quote"):
    tenant = c.post('/tenants', json={'name': f'OpTenant {token}'}, headers=H).json()
    camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'OpCamp {token}',
                                      'owner_operator': 'Tamesh'}, headers=H).json()
    r = c.post(f"/campaigns/{camp['id']}/leads/single", json={
        'name': 'Test Lead', 'phone': phone, 'country_code': '+91', 'email': email, 'objective': objective,
    }, headers=H)
    assert r.json()['ok'], r.text
    lead = c.get(f"/campaigns/{camp['id']}/leads").json()[0]
    return tenant, camp, lead


def test_waha_webhook_reply_scores_alerts_and_takeover(monkeypatch):
    token = os.urandom(4).hex()
    phone = f"98220{int(token[:5], 16) % 90000 + 10000}"
    wa_calls, mail_calls = [], []

    async def fake_wa(payload):
        wa_calls.append(payload)
        return {"ok": True, "event_type": "SENT", "provider": "waha"}
    async def fake_mail(payload):
        mail_calls.append(payload)
        return {"ok": True, "provider": "fake"}
    monkeypatch.setattr(alerts_mod, 'send_whatsapp', fake_wa)
    monkeypatch.setattr(alerts_mod, 'send_email', fake_mail)
    monkeypatch.setattr(settings, 'gemini_api_key', '')

    with TestClient(app) as c:
        tenant, camp, lead = _make_lead(c, token, phone, f"hot-{token}@test.local",
                                        objective="Interested in pricing")
        # campaign owner inherited at import
        assert lead.get('owner') == 'Tamesh', lead

        r = c.post('/webhooks/waha', json={
            "event": "message", "session": "default",
            "payload": {"id": f"wamid-{token}", "chatId": f"91{phone}@c.us", "fromMe": False,
                        "body": "What is the price? Please call me"},
        })
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['matched'] is True and d['intent'] == 'pricing_interest', d
        assert d['needs_intervention'] is True and d['alert_created'] is True, d
        assert wa_calls and wa_calls[0]['to_phone'] == settings.operator_tamesh_phone, wa_calls

        alerts = c.get('/alerts?status=OPEN').json()
        mine = [a for a in alerts if a['lead_id'] == lead['id']]
        assert mine and mine[0]['alert_type'] == 'REPLY_POSITIVE', alerts

        bad = c.patch(f"/leads/{lead['lead_uid']}/owner", json={'owner': 'Nobody'}, headers=H)
        assert bad.status_code == 400

        r = c.post(f"/leads/{lead['lead_uid']}/takeover", json={'owner': 'Pratham'}, headers=H)
        assert r.status_code == 200, r.text
        t = r.json()
        assert t['owner'] == 'Pratham' and t['human_lock'] is True and t['resolved_alerts'] >= 1, t
        assert not [a for a in c.get('/alerts?status=OPEN').json() if a['lead_id'] == lead['id']]

        leads = c.get(f"/campaigns/{camp['id']}/leads", params={'needs_intervention': 'true', 'sort': 'priority'}).json()
        assert any(l['id'] == lead['id'] and l['tier'] in ('WARM', 'HOT') for l in leads), leads


def test_gemini_fake_and_rules_fallback(monkeypatch):
    class FakeResp:
        status_code = 200
        text = ""
        def __init__(self, text):
            self._text = text
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": self._text}]}}]}
    class FakeClient:
        response_text = '[{"lead_uid":"u1","tier":"HOT","score":91,"reason":"asked for price","suggested_next_action":"Call now","needs_human_intervention":true}]'
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, params=None, json=None):
            return FakeResp(type(self).response_text)

    monkeypatch.setattr(qual.httpx, 'AsyncClient', FakeClient)
    monkeypatch.setattr(settings, 'gemini_api_key', 'test-key')
    monkeypatch.setattr(settings, 'gemini_enabled', True)
    out = asyncio.run(qual._score_with_gemini([{"lead_uid": "u1", "name": "A", "objective": "price"}]))
    assert out and out['u1']['tier'] == 'HOT' and out['u1']['score'] == 91 and out['u1']['source'] == 'gemini', out

    FakeClient.response_text = 'this is not json'
    out = asyncio.run(qual._score_with_gemini([{"lead_uid": "u1"}]))
    assert out is None  # caller falls back to rules


def test_alert_dedupe_and_scanner_waha_transition(monkeypatch):
    async def fake_wa(payload):
        return {"ok": True, "event_type": "SENT"}
    async def fake_mail(payload):
        return {"ok": True}
    monkeypatch.setattr(alerts_mod, 'send_whatsapp', fake_wa)
    monkeypatch.setattr(alerts_mod, 'send_email', fake_mail)
    down = {"mode": "MOCK", "detail": "WAHA unreachable: test"}
    async def fake_probe_down():
        return down
    async def fake_probe_up():
        return {"mode": "LIVE", "detail": "WORKING"}
    monkeypatch.setattr(alerts_mod, 'probe_whatsapp_gateway', fake_probe_down)

    token = os.urandom(3).hex()
    async def scenario():
        from app.database import SessionLocal, init_db
        from app.models import Alert
        from sqlalchemy import select
        await init_db()  # create tables when run without a TestClient lifespan
        async with SessionLocal() as db:
            a1, c1 = await alerts_mod.create_alert(db, alert_type='WAHA_DOWN', dedupe_key=f'test-dedupe-{token}',
                                                   title='t', detail='d')
            a2, c2 = await alerts_mod.create_alert(db, alert_type='WAHA_DOWN', dedupe_key=f'test-dedupe-{token}',
                                                   title='t2', detail='d2')
            assert c1 is True and c2 is False and a1.id == a2.id
            await db.commit()
            summary = await alerts_mod.run_operator_checks(db)
            assert summary['created'] >= 0
            open_rows = (await db.execute(select(Alert).where(Alert.alert_type == 'WAHA_DOWN', Alert.status == 'OPEN'))).scalars().all()
            assert open_rows, "scanner should have an open WAHA_DOWN alert while probe is down"
            monkeypatch.setattr(alerts_mod, 'probe_whatsapp_gateway', fake_probe_up)
            await alerts_mod.run_operator_checks(db)
            still_open = (await db.execute(select(Alert).where(Alert.alert_type == 'WAHA_DOWN', Alert.status == 'OPEN'))).scalars().all()
            assert not still_open, "scanner should resolve WAHA_DOWN when probe recovers"
    asyncio.run(scenario())


def test_excel_import_and_smart_export():
    from openpyxl import Workbook, load_workbook
    token = os.urandom(4).hex()
    buf = io.BytesIO()
    wb = Workbook(); ws = wb.active; ws.title = "Leads"
    ws.append(["Name", "Phone", "Email", "Objective"])
    for i in range(3):
        ws.append([f"Lead{i}", f"98220{20000 + i}", f"xl{i}-{token}@test.local", "price quote" if i == 0 else "follow up"])
    wb.save(buf)
    with TestClient(app) as c:
        tenant = c.post('/tenants', json={'name': f'XlTenant {token}'}, headers=H).json()
        camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'XlCamp {token}'}, headers=H).json()
        r = c.post(f"/campaigns/{camp['id']}/leads/import",
                   files={'file': (f'leads-{token}.xlsx', buf.getvalue(),
                                   'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}, headers=H)
        assert r.status_code == 200, r.text
        summary = r.json()
        assert summary['imported'] == 3 and summary.get('export_url'), summary

        r = c.get(f"/campaigns/{camp['id']}/export.xlsx", headers=H)
        assert r.status_code == 200, r.text
        wb2 = load_workbook(io.BytesIO(r.content))
        assert wb2.sheetnames[0] == "Dashboard & Rules" and "Leads" in wb2.sheetnames, wb2.sheetnames
        dash = wb2["Dashboard & Rules"]; leads_ws = wb2["Leads"]
        assert len(dash._charts) == 2, dash._charts
        formulas = [c.value for row in dash.iter_rows() for c in row
                    if isinstance(c.value, str) and c.value.startswith("=COUNTIF")]
        assert formulas, "expected live COUNTIF KPI formulas"
        assert len(leads_ws.conditional_formatting._cf_rules) >= 1
        header_vals = [c.value for c in leads_ws[1]]
        assert "Tier" in header_vals and "Status" in header_vals and "Owner" in header_vals
        assert leads_ws.max_row == 4
