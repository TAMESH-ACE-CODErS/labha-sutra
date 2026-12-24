from __future__ import annotations
import asyncio, os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_intervals.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app
import app.services.dispatcher as disp

H = {"X-API-Key": "labha-admin-dev-key"}


def _setup(c, token, channel="WHATSAPP"):
    tenant = c.post('/tenants', json={'name': f'IntTenant {token}'}, headers=H).json()
    camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'IntCamp {token}'}, headers=H).json()
    tpl = c.post('/templates', json={
        'campaign_id': camp['id'], 'name': f'IntTpl {token}', 'channel': channel,
        'subject': 'Hello [Name]', 'body_template': 'Hi [Name] {{DEMO_URL}}', 'fallback_map': {'Name': 'there'},
    }, headers=H).json()
    lead = c.post(f"/campaigns/{camp['id']}/leads/single", json={
        'name': 'Asha', 'phone': '9822012345', 'country_code': '+91', 'email': f'int-{token}@test.local',
    }, headers=H).json()
    return tenant, camp, tpl, lead


def test_interval_validation_and_persistence():
    token = os.urandom(4).hex()
    with TestClient(app) as c:
        r = c.get('/sending/intervals')
        assert r.status_code == 200
        d = r.json()
        assert d['email']['min_delay_sec'] >= 10
        assert d['whatsapp']['max_delay_sec'] >= d['whatsapp']['min_delay_sec']

        bad = c.post('/sending/intervals', json={'email_min_delay_sec': 5, 'email_max_delay_sec': 30}, headers=H)
        assert bad.status_code == 400
        assert 'at least 10' in bad.json()['detail']

        bad2 = c.post('/sending/intervals', json={'whatsapp_min_delay_sec': 60, 'whatsapp_max_delay_sec': 30}, headers=H)
        assert bad2.status_code == 400

        bad3 = c.post('/sending/intervals', json={'email_min_delay_sec': 30, 'email_max_delay_sec': 900}, headers=H)
        assert bad3.status_code == 400

        ok = c.post('/sending/intervals', json={
            'email_min_delay_sec': 30, 'email_max_delay_sec': 90,
            'whatsapp_min_delay_sec': 45, 'whatsapp_max_delay_sec': 120,
        }, headers=H)
        assert ok.status_code == 200
        body = ok.json()
        assert body['email']['min_delay_sec'] == 30
        assert body['whatsapp']['max_delay_sec'] == 120
        # persisted
        again = c.get('/sending/intervals').json()
        assert again['email']['max_delay_sec'] == 90
        assert again['whatsapp']['min_delay_sec'] == 45


def test_preview_exposes_intervals_and_estimate():
    token = os.urandom(4).hex()
    with TestClient(app) as c:
        tenant, camp, tpl, lead = _setup(c, token, channel="WHATSAPP")
        c.post('/sending/intervals', json={'whatsapp_min_delay_sec': 45, 'whatsapp_max_delay_sec': 120}, headers=H)
        r = c.post(f"/campaigns/{camp['id']}/send/preview", json={'template_id': tpl['id'], 'rotation_mode': 'single'}, headers=H)
        assert r.status_code == 200
        d = r.json()
        assert d['active_interval']['min_delay_sec'] == 45
        assert d['active_interval']['max_delay_sec'] == 120
        assert d['estimated_batch_duration']['min_delay_sec'] == 45
        assert 'estimated_total_sec' in d['estimated_batch_duration']
        assert d['intervals']['email']['min_delay_sec'] >= 10


def test_dispatcher_applies_random_delay_and_logs(monkeypatch):
    token = os.urandom(4).hex()
    from app.config import settings
    monkeypatch.setattr(settings, 'gmail_smtp_user', f'int-{token}@example.com')
    monkeypatch.setattr(settings, 'email_daily_cap', 100)
    monkeypatch.setattr(settings, 'email_warmup_mode', False)
    with TestClient(app) as c:
        tenant, camp, tpl, lead = _setup(c, token, channel="EMAIL")
        # add a second lead so there is a gap
        c.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': 'Bina', 'phone': '9822012346', 'country_code': '+91', 'email': f'int2-{token}@test.local',
        }, headers=H)
        c.post('/sending/intervals', json={'email_min_delay_sec': 11, 'email_max_delay_sec': 11}, headers=H)

        delays = []
        async def fake_sleep(sec):
            delays.append(sec)
        sent = []
        async def fake_sender(payload):
            sent.append(payload)
            return {"ok": True, "provider": "fake_email", "event_type": "SENT"}
        monkeypatch.setattr(disp, 'CHANNEL_SENDERS', {**disp.CHANNEL_SENDERS, 'EMAIL': fake_sender})
        monkeypatch.setattr(disp.asyncio, 'sleep', fake_sleep)
        monkeypatch.setattr(disp.random, 'randint', lambda a,b: 11)

        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl['id'], 'dry_run': False, 'confirm': True, 'force': True,
        }, headers=H)
        assert r.status_code == 200
        data = r.json()
        # background job
        job_id = data.get('job_id')
        if job_id:
            for _ in range(50):
                job = c.get(f"/send/jobs/{job_id}").json()
                if job.get('status') in ('done', 'failed', 'error'):
                    data = job.get('result') or job
                    break
                import time; time.sleep(0.05)
        assert data.get('sent') == 2, data
        assert delays == [11]  # one gap between two messages
        assert len(sent) == 2
        details = data.get('details') or []
        assert details[0].get('delay_applied_sec') == 0
        assert details[1].get('delay_applied_sec') == 11
