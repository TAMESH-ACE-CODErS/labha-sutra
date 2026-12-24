"""Rotation engine + demo registry tests. No live sends (fake WA sender)."""
import asyncio, io, os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_rotation.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from types import SimpleNamespace
from fastapi.testclient import TestClient
from app.main import app
import app.services.dispatcher as disp
from app.config import settings
import app.services.demo_registry as demo_registry_svc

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


def _phone(n):
    return f"98220{10000 + n % 80000}"


def _setup(c, token):
    tenant = c.post('/tenants', json={'name': f'RotTenant {token}'}, headers=H).json()
    camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'RotCamp {token}', 'max_per_contact': 10}, headers=H).json()
    return tenant, camp


def _tpl(c, camp, name, niche="general", weight=100, seq=1, channel="WHATSAPP", body="Hi [Name] demo [DEMO_URL]"):
    r = c.post('/templates', json={
        'campaign_id': camp['id'], 'name': name, 'channel': channel, 'niche': niche,
        'weight_pct': weight, 'sequence_step': seq, 'body_template': body,
        'fallback_map': {'Name': 'there'},
    }, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def _lead(c, camp, phone, email, name="Asha"):
    r = c.post(f"/campaigns/{camp['id']}/leads/single", json={
        'name': name, 'phone': phone, 'country_code': '+91', 'email': email,
    }, headers=H)
    assert r.json()['ok'], r.text
    return [l for l in c.get(f"/campaigns/{camp['id']}/leads").json() if l['normalized_phone'] == f"+91{phone}"][0]


def _set_lead_niche_city(lead_uid, niche, city):
    async def go():
        from app.database import SessionLocal, init_db
        from app.models import Lead
        from sqlalchemy import select
        await init_db()
        async with SessionLocal() as db:
            lead = (await db.execute(select(Lead).where(Lead.lead_uid == lead_uid))).scalar_one()
            lead.niche = niche; lead.city = city
            await db.commit()
    asyncio.run(go())


def _sendlog_rows(campaign_id):
    async def go():
        from app.database import SessionLocal, init_db
        from app.models import SendLog
        from sqlalchemy import select
        await init_db()
        async with SessionLocal() as db:
            return (await db.execute(select(SendLog).where(SendLog.campaign_id == campaign_id)
                                     .order_by(SendLog.created_at.asc()))).scalars().all()
    return asyncio.run(go())


def test_weighted_preview_assignments_and_purity(monkeypatch):
    token = os.urandom(4).hex(); n = int(token[:5], 16)
    with TestClient(app) as c:
        tenant, camp = _setup(c, token)
        t50 = _tpl(c, camp, f'DentalA {token}', niche="dental", weight=50)
        t30 = _tpl(c, camp, f'DentalB {token}', niche="dental", weight=30)
        tg = _tpl(c, camp, f'General {token}', niche="general", weight=20)
        lead = _lead(c, camp, _phone(n), f"w-{token}@test.local")
        _set_lead_niche_city(lead['lead_uid'], "dental", "Pune")
        before_state = c.get('/demos/registry').json()['demo_state']

        r = c.post(f"/campaigns/{camp['id']}/send/preview", json={
            'template_id': t50['id'], 'rotation_mode': 'weighted'}, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['count'] == 1 and d['assignments'], d
        row = d['rows'][0]
        assert row['template_id'] in (t50['id'], t30['id']), row  # exact-niche pool, not general
        assert row['demo_url'].startswith('https://dental-demo-'), row
        assert row['competitor_name'] and 'CitySmile' in row['competitor_name'], row
        assert d['assignments'][0]['template_id'] == row['template_id']
        # preview purity: demo cursor untouched, no send logs written
        after_state = c.get('/demos/registry').json()['demo_state']
        assert after_state == before_state, (before_state, after_state)
        assert _sendlog_rows(camp['id']) == []


def test_sequence_progression_and_demo_alternation(monkeypatch):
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
        tenant, camp = _setup(c, token)
        s1 = _tpl(c, camp, f'Seq1 {token}', niche="general", seq=1)
        s2 = _tpl(c, camp, f'Seq2 {token}', niche="general", seq=2)
        s3 = _tpl(c, camp, f'Seq3 {token}', niche="general", seq=3)
        lead = _lead(c, camp, _phone(n), f"seq-{token}@test.local")
        for _ in range(3):
            r = c.post(f"/campaigns/{camp['id']}/send", json={
                'template_id': s1['id'], 'rotation_mode': 'sequence', 'check_whatsapp': False,
                'dry_run': False, 'confirm': True, 'force': True,
            }, headers=H)
            assert r.status_code == 200
            d = _poll_job(c, r.json())
            assert d['sent'] == 1, d
        logs = _sendlog_rows(camp['id'])
        assert [l.template_id for l in logs] == [s1['id'], s2['id'], s3['id']], [(l.template_id, l.status) for l in logs]
        assert all(l.demo_url.startswith('https://erster-mond') for l in logs), [l.demo_url for l in logs]
        # exhausted sequence reuses final step — but same-day resend of step 3 is
        # legitimately blocked by per-template idempotency (next-day follow-ups work)
        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': s1['id'], 'rotation_mode': 'sequence', 'check_whatsapp': False,
            'dry_run': False, 'confirm': True, 'force': True,
        }, headers=H)
        d = _poll_job(c, r.json())
        assert d['sent'] == 0, d
        assert len(_sendlog_rows(camp['id'])) == 3
        from app.services.rotation import select_template
        pool = [SimpleNamespace(sequence_step=1), SimpleNamespace(sequence_step=2), SimpleNamespace(sequence_step=3)]
        picked, _w = select_template(pool, 'sequence', sequence_step_needed=9)
        assert picked.sequence_step == 3


def test_demo_alternation_assignments_honored_on_live_send(monkeypatch):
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
        tenant, camp = _setup(c, token)
        t1 = _tpl(c, camp, f'AltA {token}', niche="dental", weight=50)
        t2 = _tpl(c, camp, f'AltB {token}', niche="dental", weight=50)
        l1 = _lead(c, camp, _phone(n), f"a1-{token}@test.local")
        l2 = _lead(c, camp, _phone(n + 1), f"a2-{token}@test.local")
        _set_lead_niche_city(l1['lead_uid'], "dental", "Pune")
        _set_lead_niche_city(l2['lead_uid'], "dental", "Pune")
        prev = c.post(f"/campaigns/{camp['id']}/send/preview", json={
            'template_id': t1['id'], 'rotation_mode': 'single'}, headers=H).json()
        urls = [a['demo_url'] for a in prev['assignments']]
        assert len(urls) == 2 and urls[0] != urls[1], urls  # alternates

        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': t1['id'], 'rotation_mode': 'single', 'assignments': prev['assignments'],
            'check_whatsapp': False,
            'dry_run': False, 'confirm': True, 'force': True,
        }, headers=H)
        assert r.status_code == 200
        d = _poll_job(c, r.json())
        assert d['sent'] == 2, d
        bodies = [p['body'] for p in calls]
        assert urls[0] in bodies[0] and urls[1] in bodies[1], (urls, bodies)
        logs = _sendlog_rows(camp['id'])
        assert [l.demo_url for l in logs] == urls


def test_competitor_rules_and_gemini_pick(monkeypatch):
    registry = {"version": 1, "niches": {"dental": {"label": "Dental", "demos": [], "competitors": [
        {"city": "Mumbai", "competitor_name": "MumbaiSmile", "website_url": "https://m.test", "rating_or_reviews": "4.9 (900)", "what_they_have": "booking", "gap_line": "While [COMPETITOR_NAME] books online, others wait.", "active": True},
        {"city": "Pune", "competitor_name": "PuneSmile", "website_url": "https://p.test", "rating_or_reviews": "4.5 (100)", "what_they_have": "reviews", "gap_line": "While [COMPETITOR_NAME] collects reviews, others blend in.", "active": True},
    ]}}}
    lead = SimpleNamespace(niche="dental", city="Pune", raw_columns_json={})

    class FakeResp:
        status_code = 200
        text = ""
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"index": 1}'}]}}]}
    class FakeClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, params=None, json=None):
            return FakeResp()

    from app.config import settings
    picked = asyncio.run(demo_registry_svc.competitor_for_lead(None, lead, registry=registry, use_gemini=False))
    assert picked['competitor_name'] == 'PuneSmile', picked  # city match beats higher rating elsewhere
    vars_ = demo_registry_svc.demo_variables({"name": "d1", "url": "https://d.test", "highlight_feature": "slider"}, picked)
    assert vars_['COMPETITOR_SUMMARY'].startswith('While PuneSmile'), vars_

    monkeypatch.setattr(demo_registry_svc.httpx, 'AsyncClient', FakeClient)
    monkeypatch.setattr(settings, 'gemini_api_key', 'test-key')
    picked2 = asyncio.run(demo_registry_svc.competitor_for_lead(None, lead, registry=registry, use_gemini=True))
    assert picked2['competitor_name'] == 'MumbaiSmile', picked2  # Gemini index 1 (rules order had Pune first) overrides


def test_registry_excel_roundtrip():
    from openpyxl import load_workbook
    with TestClient(app) as c:
        r = c.get('/demos/registry.xlsx', headers=H)
        assert r.status_code == 200, r.text
        wb = load_workbook(io.BytesIO(r.content))
        assert wb.sheetnames == ["Demos", "Competitors"], wb.sheetnames
        r2 = c.post('/demos/registry/import',
                    files={'file': ('reg.xlsx', r.content,
                                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}, headers=H)
        assert r2.status_code == 200, r2.text
        assert 'dental' in r2.json()['registry']['niches']
